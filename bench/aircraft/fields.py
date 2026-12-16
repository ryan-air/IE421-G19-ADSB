"""Offline field oracles for selected ME/MB fields, never infer BDS from truth."""
from collections import Counter
import json
import sys
from time import perf_counter


def remainder(word):
    while word.bit_length() > 24:
        word ^= 0x1fff409 << (word.bit_length()-25)
    return word


SYNDROME = {remainder(1<<i): 1<<i for i in range(112)}


def validate(raw, repair=False):
    if len(raw)!=14:
        raise ValueError('length')
    df = raw[0]>>3
    if df==19:
        return None
    if df not in (17,18):
        raise ValueError('not ES')
    bits = int.from_bytes(raw,'big')
    error = remainder(bits)
    if error:
        correction = SYNDROME.get(error,0)
        if not repair or not correction or correction.bit_length()>107:
            raise ValueError('parity')
        bits ^= correction
    return (bits>>24)&((1<<56)-1)


def baseline(me, register=None):
    bits = f'{me:056b}'
    def field(a,b):
        return int(bits[a-1:b],2)
    if register=='5,0':
        out = {}
        if field(12,12):
            out['trk'] = field(13,23)*360/2048
        if field(24,24):
            out['gs'] = 2*field(25,34)
        return out
    tc = field(1,5)
    if tc==29 and field(6,7) in (0,1):
        return dict(nacp=field(40,43),sil=field(45,46),nicbaro=field(44,44))
    if tc==31 and field(41,43) in (1,2):
        return dict(version=field(41,43),nacp=field(45,48),sil=field(51,52))
    if tc in (20,21,22) and field(16,16):
        return dict(alt=25*int(bits[8:15]+bits[16:20],2)-1000)
    return {}


def packed(me, register=None):
    if register=='5,0':
        track,speed = (me>>33)&4095,(me>>22)&2047
        if (0<track<2048) or (0<speed<1024):
            raise ValueError('status conflict')
        out = {}
        if track:
            out['trk'] = (track&2047)*45/256
        if speed:
            out['gs'] = (speed&1023)*2
        return out
    tc = me>>51
    if tc==29:
        subtype = (me>>49)&3
        if subtype>1 or (subtype==0 and (me & ((1<<45)|(31<<5)))):
            raise ValueError('unsupported or reserved')
        result = dict(nacp=(me>>13)&15,sil=(me>>10)&3,nicbaro=(me>>12)&1)
        if subtype == 1:
            # DO-260B target state. Zero codes suppress altitude and QNH.
            altitude = (me >> 36) & 2047
            pressure = (me >> 27) & 511
            if altitude:
                result.update(alt=(altitude-1)*32, fms=(me >> 47) & 1)
            if pressure:
                result['baro'] = (999+pressure)*0.8
            if me & (1 << 26):
                result['hdg'] = ((me >> 17) & 511)*360/512
            if me & (1 << 9):
                for name, shift in [('ap',8), ('vnav',7), ('hold',6), ('app',4), ('lnav',2)]:
                    result[name] = (me >> shift) & 1
            result['tcas'] = (me >> 3) & 1
        return result
    if tc==31 and ((me>>13)&7) in (1,2):
        return dict(version=(me>>13)&7,nacp=(me>>8)&15,sil=(me>>4)&3)
    if 20<=tc<=22:
        code = (me>>36)&4095
        if code&16:
            return dict(alt=25*((code>>5)*16+(code&15))-1000)
    return {}


def compare(path):
    cases = []
    audit = Counter()
    with open(path) as src:
        for line in src:
            row = json.loads(line)
            audit['rows'] += 1
            if row.get('commb',{}).get('bds')!='5,0' and not (
                row.get('st')=='ok' and row.get('df') in (17,18) and
                row.get('tc') in (20,21,22,29,31)):
                continue
            raw = bytes.fromhex(row['hex'])
            if len(raw)!=14:
                raise ValueError('invalid selected frame length')
            if row.get('commb',{}).get('bds')=='5,0':
                cases.append((int.from_bytes(raw[4:11],'big'),'5,0',row['commb']))
            elif row.get('st')=='ok' and row.get('tc') in (20,21,22,29,31):
                if row['df']==18 and raw[0]&7 not in (0,1,6):
                    audit['outside_direct_es_scope'] += 1
                    continue
                me = validate(raw)
                if me>>51 != row['tc']:
                    raise ValueError('type code disagreement')
                if row['tc']==31 and ((me>>48)&7)>1:
                    audit['reserved_op_subtype'] += 1
                    continue
                cases.append((me,None,row.get('tgt',row.get('op',row))))
    if not cases:
        raise ValueError('no selected frames')
    result = {'input':dict(audit)}
    for fn in (baseline,packed):
        counts = Counter()
        start = perf_counter()
        for me,reg,ref in cases:
            try:
                values = fn(me,reg)
            except ValueError:
                counts['rejected']+=1
                continue
            if fn is packed and not reg and me>>51==29 and (me>>49)&3==1:
                for field in ('alt','hdg','fms','baro','ap','vnav','hold','app','lnav'):
                    if field in ref and field not in values:
                        counts['reference_only_'+field]+=1
                        counts['differences']+=1
            if not values:
                counts['unsupported']+=1
            for key,value in values.items():
                counts[key]+=1
                if not isinstance(ref.get(key),(int,float)) or not abs(ref[key]-value)<=.0001:
                    counts['differences']+=1
                    counts['different_'+key]+=1
        result[fn.__name__]=dict(counts,seconds=perf_counter()-start,cases=len(cases))
    return result


if __name__=='__main__':
    print(json.dumps(compare(sys.argv[1]),indent=2))
