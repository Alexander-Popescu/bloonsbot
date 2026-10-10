import zipfile, zlib, sys, struct, os
def keys_init(pw):
    k=[0x12345678,0x23456789,0x34567890]
    for c in pw: upd(k,c)
    return k
def crc(c,b): return zlib.crc32(bytes([b]), c ^ 0xffffffff) ^ 0xffffffff
def upd(k,b):
    k[0]=crc(k[0],b); k[1]=(k[1]+(k[0]&0xff))&0xffffffff; k[1]=(k[1]*134775813+1)&0xffffffff
    k[2]=crc(k[2],(k[1]>>24)&0xff)
def dec(data,pw):
    k=keys_init(pw); out=bytearray()
    for b in data:
        t=(k[2]|2)&0xffff; p=b^(((t*(t^1))>>8)&0xff); upd(k,p); out.append(p)
    return bytes(out)
def read(zf, fp, info, pw):
    fp.seek(info.header_offset); h=fp.read(30)
    n,e=struct.unpack('<HH',h[26:30]); fp.seek(info.header_offset+30+n+e)
    raw=dec(fp.read(info.compress_size),pw)[12:]
    return zlib.decompress(raw,-15) if info.compress_type==8 else raw
if __name__=='__main__':
    src,pw,outdir=sys.argv[1],sys.argv[2].encode(),sys.argv[3]
    prefixes=sys.argv[4:]
    zf=zipfile.ZipFile(src); fp=open(src,'rb'); ok=bad=0
    for i in zf.infolist():
        if i.is_dir() or (prefixes and not i.filename.startswith(tuple(prefixes))): continue
        try:
            d=read(zf,fp,i,pw)
            if zlib.crc32(d)!=i.CRC: raise ValueError('crc')
            p=os.path.join(outdir,i.filename); os.makedirs(os.path.dirname(p),exist_ok=True); open(p,'wb').write(d); ok+=1
        except Exception as ex: bad+=1; print('FAIL',i.filename,ex)
    print('ok',ok,'bad',bad)
