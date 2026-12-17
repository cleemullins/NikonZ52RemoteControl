"""Reads a crash dump without a debugger or symbols, for an entry in "Nikon SDK Crashes.md".

    python tools/read_crash.py .local/failures/2026-12-16T23-22-20_crash     (a failure folder, or a .dmp file)

Prints the exception, the crashing thread's stack, and any other thread that is inside the Nikon SDK. The stack is
unwound with each module's own unwind data, so the same DLLs must still be installed ("file on disk differs" otherwise).
A name is shown only where a function is exported; otherwise the function's start address.
"""
import bisect
import json
import os
import struct
import sys

NIKON = ("NkRoyalmile", "NkdPTP", "ControlServiceLayer")


def u(f,b,o): return struct.unpack_from(f, b, o)
class PE:
    def __init__(s,path):
        s.ok=False
        try: s.b=open(path,'rb').read()
        except OSError: return
        b=s.b; pe=u('<I',b,0x3c)[0]; s.n,s.ts=u('<HI',b,pe+6); opt=pe+24; s.magic=u('<H',b,opt)[0]
        s.size=u('<I',b,opt+56)[0]; s.hdr=u('<I',b,opt+60)[0]; dd=opt+(112 if s.magic==0x20b else 96)
        s.exp=u('<II',b,dd); s.pd=u('<II',b,dd+24); so=opt+u('<H',b,pe+20)[0]
        s.sec=[u('<IIII',b,so+40*i+8) for i in range(s.n)]; s.ok=True
        s.names={}
        if s.exp[0]:
            e=s.rd(s.exp[0],40); nf,nn,af,an,ao=u('<IIIII',e,20)
            for i in range(nn):
                r=u('<I',s.rd(an+4*i,4),0)[0]; o=u('<H',s.rd(ao+2*i,2),0)[0]; f=u('<I',s.rd(af+4*o,4),0)[0]
                s.names.setdefault(f,s.rd(r,200).split(b'\0')[0].decode('latin1'))
        p=s.rd(s.pd[0],s.pd[1]) if s.magic==0x20b else b''
        s.rf=[u('<III',p,i) for i in range(0,len(p)//12*12,12)]; s.st=[x[0] for x in s.rf]
    def rd(s,rva,n):
        if rva<s.hdr: return s.b[rva:rva+n]
        for vs,va,rs,ro in s.sec:
            if va<=rva<va+max(vs,rs):
                o=rva-va; return (s.b[ro+o:ro+min(rs,o+n)] if o<rs else b'').ljust(min(n,max(vs,rs)-o),b'\0')
        return b''
    def func(s,rva):
        i=bisect.bisect_right(s.st,rva)-1
        if i<0 or rva>=s.rf[i][1]: return None
        r=s.rf[i]
        for _ in range(8):
            h=s.rd(r[2],4)
            if len(h)<4 or not (h[0]>>3)&4: break
            r=u('<III',s.rd(r[2]+4+2*((h[2]+1)&~1),12),0)
        return r[0]
CACHE={}
def pe(p):
    if p not in CACHE: CACHE[p]=PE(p)
    return CACHE[p]
class Dump:
    def __init__(s,p):
        s.b=b=open(p,'rb').read(); n,rva=u('<II',b,8); s.D={}
        for i in range(n):
            t,z,r=u('<III',b,rva+12*i); s.D[t]=(z,r)
        r=s.D[4][1]; s.M=[]
        for i in range(u('<I',b,r)[0]):
            base,size,ck,ts,nr=u('<QIIII',b,r+4+108*i); L=u('<I',b,nr)[0]
            s.M.append((base,size,ts,b[nr+4:nr+4+L].decode('utf-16le')))
        s.M.sort(); s.mb=[m[0] for m in s.M]
        if 9 in s.D:                                    # a full-memory dump (saved for a hang)
            r=s.D[9][1]; n,at=u('<QQ',b,r); s.R=[]
            for i in range(n):
                a,z=u('<QQ',b,r+16+16*i); s.R.append((a,z,at)); at+=z
            s.R.sort()
        else:
            r=s.D[5][1]; s.R=sorted(u('<QII',b,r+4+16*i) for i in range(u('<I',b,r)[0]))
        s.rb=[x[0] for x in s.R]
        r=s.D[3][1]; s.T=[]
        for i in range(u('<I',b,r)[0]):
            tid,su,pc,pr,teb,ss,sz,sr,cz,cr=u('<IIIIQQIIII',b,r+4+48*i); s.T.append((tid,cz,cr))
        s.names={}
        if 24 in s.D:
            r=s.D[24][1]
            for i in range(u('<I',b,r)[0]):
                tid,nr=u('<IQ',b,r+4+12*i); L=u('<I',b,nr)[0]; s.names[tid]=b[nr+4:nr+4+L].decode('utf-16le')
        if 6 in s.D: r=s.D[6][1]; s.etid=u('<I',b,r)[0]; s.ectx=u('<II',b,r+160)
    def mod(s,a):
        i=bisect.bisect_right(s.mb,a)-1
        return s.M[i] if i>=0 and a<s.M[i][0]+s.M[i][1] else None
    def read(s,a,n):
        i=bisect.bisect_right(s.rb,a)-1
        if i>=0:
            st,z,r=s.R[i]
            if a<st+z: return s.b[r+a-st:r+min(z,a-st+n)]
        m=s.mod(a)
        if m:
            q=pe(m[3])
            if q.ok and q.ts==m[2]: return q.rd(a-m[0],n)
        return b''
    def sym(s,a,ret=True):
        m=s.mod(a)
        if not m: return f'{a:#x} (no module)'
        q=pe(m[3]); rv=a-m[0]; t=f'{os.path.basename(m[3])}+{rv:#x}'
        if not q.ok or q.ts!=m[2]: return t+'  [file on disk differs]'
        f=q.func(rv-1 if ret else rv)
        if f is not None: t+=f"  {q.names[f]+f'+{rv-f:#x}' if f in q.names else f'(function at +{f:#x})'}"
        return t
    def walk(s,ctx,maxn=64):
        # x64 unwinder driven by each module's own .pdata/.xdata
        R=list(u('<16Q',ctx,0x78)); rip=u('<Q',ctx,0xf8)[0]; out=[]; first=True
        q8=lambda a:(lambda b:u('<Q',b,0)[0] if len(b)==8 else None)(s.read(a,8))
        while len(out)<maxn and rip:
            out.append((rip,R[4],s.sym(rip,not first))); m=s.mod(rip)
            if not m: break
            q=pe(m[3])
            if not q.ok or q.ts!=m[2]: break
            rv=rip-m[0]; i=bisect.bisect_right(q.st,rv)-1
            rf=q.rf[i] if i>=0 and rv<q.rf[i][1] else None; done=False
            off=rv-rf[0] if rf else 0; top=True
            while rf:
                h=q.rd(rf[2],4); ver,fl=h[0]&7,h[0]>>3; pro,cnt,fr=h[1],h[2],h[3]
                cs=q.rd(rf[2]+4,2*cnt); k=0
                base=R[4]
                if fr&15:
                    # frame register valid once UWOP_SET_FPREG has run
                    j=0; sf=None
                    while j<cnt:
                        o,c=cs[2*j],cs[2*j+1]; op,inf=c&15,c>>4
                        if op==3: sf=o
                        j+={0:1,1:2+(inf==1),2:1,3:1,4:2,5:3,6:1,7:1,8:2,9:3,10:1}.get(op,1)
                    if not top or sf is None or off>=sf: base=R[fr&15]-(fr>>4)*16
                while k<cnt:
                    o,c=cs[2*k],cs[2*k+1]; op,inf=c&15,c>>4
                    n={0:1,1:2+(inf==1),2:1,3:1,4:2,5:3,6:1,7:1,8:2,9:3,10:1}.get(op,1)
                    if not top or o<=off or op==6:
                        if op==0:
                            v=q8(R[4]); 
                            if v is None: return out,'stack memory missing'
                            R[inf]=v; R[4]+=8
                        elif op==1: R[4]+= u('<H',cs,2*k+2)[0]*8 if inf==0 else u('<I',cs,2*k+2)[0]
                        elif op==2: R[4]+=inf*8+8
                        elif op==3: R[4]=R[fr&15]-(fr>>4)*16
                        elif op==4: 
                            v=q8(base+u('<H',cs,2*k+2)[0]*8)
                            if v is not None: R[inf]=v
                        elif op==5:
                            v=q8(base+u('<I',cs,2*k+2)[0])
                            if v is not None: R[inf]=v
                        elif op==10:
                            sp=R[4]+(8 if inf else 0); rip=q8(sp); R[4]=q8(sp+24); done=True
                    k+=n
                if fl&4: rf=u('<III',q.rd(rf[2]+4+2*((cnt+1)&~1),12),0); top=False
                else: rf=None
            if not done:
                rip=q8(R[4]); R[4]+=8
            if rip is None: return out,'stack memory missing'
            first=False
        return out,'end'


def main():
    path = sys.argv[1]
    folder = path if os.path.isdir(path) else None
    info = {}
    if folder:
        with open(os.path.join(folder, "failure.json"), encoding="utf-8") as f:
            info = json.load(f)
        print(f"{info['when']}  {info['kind']}, exit code {info['exit_code']}, during '{' '.join(info['command'])}', after "
              f"{info['ran_for_s']} s, live view {'on' if info['live_view'] else 'off'}")
        if info["command"][0].startswith("test-"):
            print("This one was caused on purpose: it does not belong in the report.")
        if info["exit_code"] == "0x00000001" and info["kind"] != "hang":
            print("This one was ended by another program, not by the SDK: it does not belong in the report.")
        path = os.path.join(folder, "nikcam.dmp")
    if not os.path.exists(path):
        sys.exit("no memory dump was saved")
    d = Dump(path)
    if 6 in d.D:
        r = d.D[6][1]
        code = u("<I", d.b, r + 8)[0]
        n = u("<I", d.b, r + 32)[0]
        print(f"exception {code:#010x}, parameters {[hex(x) for x in u('<15Q', d.b, r + 40)[:n]]}, thread {d.etid}")
        z, c = d.ectx
        frames, why = d.walk(d.b[c:c + z])
        for i, (_, _, text) in enumerate(frames):
            print(f"  {i:02d}  {text}")
        if why != "end":
            print("  stopped:", why)
    for name in ("ControlServiceLayer.dll", "NkdPTP.dll", "NkRoyalmile.dll"):
        for base, size, ts, p in d.M:
            if os.path.basename(p) == name:
                print(f"{name}: link time stamp {ts:#x}")
    for tid, cz, cr in d.T:
        if 6 in d.D and tid == d.etid:
            continue
        frames = [x[2] for x in d.walk(d.b[cr:cr + cz])[0]]
        if any(k in x for k in NIKON for x in frames):
            print(f"thread {tid}: " + " < ".join(x.split("  ")[0] for x in frames[:12]))


if __name__ == "__main__":
    main()
