function parity = df17Parity(bits)
%DF17PARITY Compute the unoverlaid Mode S parity of an 88-bit DF17 message.
persistent polynomial
if isempty(polynomial)
    polynomial = logical(bitget(uint32(hex2dec('1FFF409')),25:-1:1));
end
remainder = [bits, false(1,24)];
for i = 1:88
    if remainder(i)
        remainder(i:i+24) = xor(remainder(i:i+24),polynomial);
    end
end
parity = remainder(89:112);
end
