// Feed a fixed research case to Group 05's existing renderer and conflict panel.
// No radio messages, network services or synthetic conflict pair.
(() => {
  const id = key => document.getElementById(key);
  const panel = document.createElement('div');
  panel.id='cen';
  panel.innerHTML = `
  <style>
    #group05-activity > :not(#cen), #group05-touch-controls button[aria-controls],
    #group05-source-control, #group05-map-dock, .cesium-viewer-toolbar {display:none!important}
    #cen {padding:14px 16px;width:296px;max-width:calc(100vw - 56px);font-variant-numeric:tabular-nums}
    #cen h2 {margin:4px 0;font-size:20px;color:#fff}
    #cen .meta {color:#b7c8d5;font-size:12px}
    #cen .row {display:flex;justify-content:space-between;gap:6px;align-items:center;flex-wrap:wrap}
    #cen input[type=range] {display:block;margin:10px 0;width:100%;cursor:pointer}
    #cen label {display:block;padding:9px 0}
    #cen #cue {min-height:2.8em;padding-top:8px;color:#ffdc75}
    #cen .read {margin-top:12px}
    #cen #gap {margin-top:7px;border-top:1px solid var(--edge);padding-top:7px}
    #cen strong {font-weight:600}
    @media(max-width:710px) { #group05-map-ui {inset:6px 6px 30px;grid-template-columns:1fr}
      #cen {padding:8px 10px;font-size:12px} #cen h2 {font-size:15px}
      #cen label, #cen #cue {padding:4px 0} #cen .read {margin-top:6px}
      #group05-touch-controls {display:none!important} }
  </style>
  <div class="meta">NTSB CEN21FA215 &nbsp;·&nbsp; 12 May 2021</div>
  <h2>Centennial approach</h2>
  <div class="row"><strong style="color:#63dbff">N280KL · 17L</strong><strong style="color:#ffb46b">N416DJ · 17R</strong></div>
  <div class="row read"><span id="clock"></span><strong id="timeleft"></strong></div>
  <input type="range" id="seek" aria-label="Seconds relative to collision" min="-60" max="0" step="1" value="-22">
  <div class="row">
    <button id="start">Start</button><button id="play">Play</button>
    <select aria-label="Playback speed" id="speed"><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></select>
    <button id="fit">Fit tracks</button>
  </div>
  <label><input id="shift" type="checkbox"> Simulate N280KL arriving 20 s later</label>
  <div id="gap" class="row"></div>
  <div id="cue"></div>
  <div class="meta">Last available fixes · 1090ES · 1 Hz replay<br>North up at reset · Grid interval 0.5 NM<br>Research only · Score is a heuristic</div>`;
  id('group05-activity').appendChild(panel);
  const status=id('group05-feed-status');
  status.textContent='Opening FAA reports…';
  window.group05Tracks.connect=(render)=>{
    fetch('centennial.csv').then(r=>r.text()).then(csv=>{
      const rows=csv.trim().split(/\r?\n/).slice(1).map(line=>{
        const [ms,pos,vel,reg,hex,link,lat,lon,z,e,n,v] = line.split(',');
        return {ms:+ms,pos:+pos,vel:+vel,reg,hex,link,lat:+lat,lon:+lon,alt_baro:+z,altitude:+z,
          gs:Math.hypot(+e,+n),track:(Math.atan2(+e,+n)*180/Math.PI+360)%360,
          baro_rate:+v,flight:reg,label:reg,on_ground:false,icaoType:reg==='N416DJ'?'SR22':'SW4',
          emitterClass:reg==='N416DJ'?'Light Aircraft':'Swearingen'};
      }).filter(r=>r.link==='1090ES');
      const ids=['N280KL','N416DJ'];
      const colors=['#63dbff','#ffb46b'].map(s=>Cesium.Color.fromCssColorString(s));
      const xyz = p=>Cesium.Cartesian3.fromDegrees(p.lon,p.lat,p.alt_baro*.3048);
      const trails=colors.map((color,i)=>viewer.entities.add({id:'past-'+i,polyline:{positions:[],width:3,material:color}}));
      // Half-mile tangent grid for scale, no online imagery. Grid is independent of the score.
      const cx=-104.877, cy=39.640, mx=85880, my=111060;
      const coord=(e,n)=>Cesium.Cartesian3.fromDegrees(cx+e/mx,cy+n/my,1850);
      for (let k=-18;k<=18;k++) {
        const a=926*k;
        for(const line of [[coord(a,-17000),coord(a,17000)],[coord(-17000,a),coord(17000,a)]])
          viewer.entities.add({polyline:{positions:line,width:1,material:Cesium.Color.fromCssColorString('#365262').withAlpha(.55)}});
      }
      const fit=()=>{
        viewer.resize();
        const w=innerWidth,h=innerHeight, narrow=w<=710;
        const left=narrow?40:365, right=narrow?36:85;
        const top=narrow?190:60,bottom=narrow?365:95;
        const meters=Math.max(5000/Math.max(155,w-left-right),7950/Math.max(165,h-top-bottom));
        const height=2080+Math.max(w,h)*meters/(2*Math.tan(viewer.camera.frustum.fov/2));
        viewer.camera.setView({destination:Cesium.Cartesian3.fromDegrees(
          cx-(left-right)*meters/(2*mx),cy+(top-bottom)*meters/(2*my),height)});
      };
      addEventListener('resize',fit);
      viewer.scene.globe.baseColor=Cesium.Color.fromCssColorString('#142935');
      viewer.imageryLayers.removeAll();
      viewer.scene.skyAtmosphere.show=false;
      viewer.scene.fog.enabled=false;
      viewer.scene.globe.showGroundAtmosphere=false;
      fit();
      function show(){
        const t=Number(id('seek').value),shift=id('shift').checked;
        const paths=ids.map((reg,i)=>{
          const now=(t-(i===0 && shift?20:0))*1000;
          return rows.filter(r=>r.reg===reg && r.ms<=now && r.ms>=Math.min(now,-60000-(i===0 && shift?20000:0))-2000);
        });
        const tracks=paths.map(p=>p.at(-1));
        if (tracks.some((r,i)=>!r || 1000*(t-(i===0 && shift?20:0))-Math.min(r.pos,r.vel)>3000)) {
          render([]); throw Error('Gap in research window');
        }
        render(tracks);
        tracks.forEach((r,i)=>{
          const ent=aircraftEntities.get(r.hex);
          ent.model.show=false;
          ent.point={pixelSize:12,color:colors[i],outlineColor:Cesium.Color.BLACK,outlineWidth:1};
          ent.label.pixelOffset=new Cesium.Cartesian2(i===0?-16:14,i===0?-28:13);
          ent.label.horizontalOrigin=i===0?Cesium.HorizontalOrigin.RIGHT:Cesium.HorizontalOrigin.LEFT;
          ent.label.fillColor=colors[i];
          ent.label.showBackground=true;
          ent.label.backgroundColor=Cesium.Color.fromCssColorString('#142935').withAlpha(.87);
          ent.label.disableDepthTestDistance=Number.POSITIVE_INFINITY;
          ent.polyline.show=false;
          coneEntities.get(r.hex+'_cone').show=false;
          trails[i].polyline.positions=paths[i].map(xyz);
        });
        const label=viewer.entities.getById('conflict_0_label');
        if (label) label.show=false;
        const distance=Cesium.Cartesian3.distance(...tracks.map(xyz))/1852;
        status.textContent=shift?'SIMULATION · N280KL shifted +20 s':'RECORDED · FAA ADS-B';
        id('clock').textContent=new Date(Date.parse('2021-05-12T16:23:52Z')+1000*t).toISOString().slice(11,19)+' UTC';
        id('timeleft').textContent=t?'T − '+(-t)+' s':'Reference time';
        id('gap').textContent='3D range '+distance.toFixed(2)+' NM   ·   Altitude gap '+Math.abs(tracks[0].altitude-tracks[1].altitude)+' ft';
        id('cue').textContent=shift?'Hypothetical spacing set upstream. Later separation is unknown.':
          t===0?'Reported collision time. The last measured fixes remain distinct.':
          t>=-36?'Cirrus cockpit alert active. The other pilot received no traffic advisory about the Cirrus.':
          'Parallel approaches on separate tower frequencies.';
        viewer.scene.requestRender();
      }
      let timer;
      const pause=()=>{clearInterval(timer);timer=undefined;id('play').textContent='Play'};
      function play(){
        if (+id('seek').value===0) id('seek').value=-60;
        show();
        id('play').textContent='Pause';
        timer=setInterval(()=>{
          id('seek').stepUp();show();
          if (+id('seek').value===0) pause();
        },1000/Number(id('speed').value));
      }
      id('start').onclick=()=>{pause();id('seek').value=-60;fit();show()};
      id('play').onclick=()=>timer?pause():play();
      id('speed').onchange=()=>{if(timer){pause();play()}};
      id('fit').onclick=fit;
      id('seek').oninput=()=>{pause();show()};
      id('shift').onchange=()=>{pause();show()};
      show();
      requestAnimationFrame(fit);
    }).catch(e=>{status.textContent='Replay unavailable · '+e.message;console.error(e)});
  };
})();
