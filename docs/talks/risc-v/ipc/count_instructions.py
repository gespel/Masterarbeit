#!/usr/bin/env python3
"""Zählt die RISC-V-Instruktionen pro Inferenz und berechnet daraus die IPC eines DPA-Kerns.

Übersetzt nn.c für die BlueField-3 und führt das Disassembly in einem kleinen RV64-Interpreter aus.
Die Laufzeiten kommen aus experiments/rpc_dpa_bench/nn_same_core.csv.
"""
import collections, csv, os, re, struct, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LLVM = "/opt/mellanox/doca/lib/x86_64-linux-gnu/dpa_llvm/bin/"
CSV = os.path.join(HERE, "../../../../experiments/rpc_dpa_bench/nn_same_core.csv")
MHZ = 1800


def disassemble():
    with tempfile.TemporaryDirectory() as d:
        obj = os.path.join(d, "nn.o")
        subprocess.run([LLVM + "clang", "--target=riscv64-unknown-elf", "-mcpu=nv-dpa-bf3", "-mcmodel=medany",
                        "-O2", "-ffreestanding", "-c", os.path.join(HERE, "nn.c"), "-o", obj], check=True)
        return subprocess.run([LLVM + "llvm-objdump", "-d", "--no-show-raw-insn", "-M", "no-aliases", obj],
                              check=True, capture_output=True, text=True).stdout


prog=[];idx={}
for l in disassemble().splitlines():
    m=re.match(r'^\s+([0-9a-f]+):\s+(\S+)\s*(.*)$',l)
    if m:
        a=int(m[1],16); idx[a]=len(prog); prog.append((a,m[2],[x.strip() for x in re.sub(r'<.*','',m[3]).split(',')] if m[3] else []))
M=(1<<64)-1
s64=lambda v:(v&M)-(1<<64) if v>>63&1 else v&M
def sx(v,b): v&=(1<<b)-1; return v-(1<<b) if v>>(b-1) else v
def run(n,seed):
    mem=bytearray(1<<16); R=collections.defaultdict(int); R['sp']=0xf000; R['a0']=0x1000; R['ra']=0xdead
    struct.pack_into('<QQ',mem,0x1000,n,seed)
    def g(r): return 0 if r=='zero' else R[r]
    def st(r,v):
        if r!='zero': R[r]=s64(v)
    def ea(o): m=re.match(r'(-?0x[0-9a-f]+|-?\d+)?\((\w+)\)',o); return ((int(m[1],0) if m[1] else 0)+g(m[2]))&M
    im=lambda x:int(x,0); pc=0; cnt=0; marks=[]; mix=collections.Counter()
    while True:
        a,op,o=prog[pc]; cnt+=1; mix[op.replace('c.','')]+=1; npc=pc+1; c=op.startswith('c.'); p=op[2:] if c else op
        if c and p in('xor','and','or','add','sub','addw') and len(o)==2: o=[o[0],o[0],o[1]]
        if c and p in('addi','slli') and len(o)==2: o=[o[0],o[0],o[1]]
        if p in('xor','and','or','add','sub','mul','min','max','addw'):
            x,y=g(o[1]),g(o[2]); v={'xor':x^y,'and':x&y,'or':x|y,'add':x+y,'sub':x-y,'mul':x*y,'min':min(x,y),'max':max(x,y),'addw':sx(x+y,32)}[p]; st(o[0],v)
        elif p in('addi','addi4spn','addi16sp'):
            if len(o)==2:o=[o[0],o[0],o[1]]
            st(o[0],g(o[1])+im(o[2]))
        elif p=='li': st(o[0],im(o[1]))
        elif p=='mv': st(o[0],g(o[1]))
        elif p=='slli': st(o[0],g(o[1])<<im(o[2]))
        elif p=='srliw': st(o[0],sx((g(o[1])&0xffffffff)>>im(o[2]),32))
        elif p=='sraiw': st(o[0],sx(g(o[1]),32)>>im(o[2]))
        elif p=='slti': st(o[0],int(g(o[1])<im(o[2])))
        elif p=='sext.b': st(o[0],sx(g(o[1]),8))
        elif p in('lb','lw','ld','ldsp'):
            e=ea(o[1]); k={'lb':1,'lw':4,'ld':8,'ldsp':8}[p]; st(o[0],int.from_bytes(mem[e:e+k],'little',signed=True))
        elif p in('sb','sd','sdsp'):
            e=ea(o[1]); k={'sb':1}.get(p,8); mem[e:e+k]=(g(o[0])&((1<<8*k)-1)).to_bytes(k,'little')
        elif p in('bne','beq'):
            if (g(o[0])!=g(o[1]))==(p=='bne'): npc=idx[int(o[2],16)]
        elif p=='j': npc=idx[int(o[0],16)]
        elif p=='jr': break
        elif p=='csrrs': marks.append((cnt,mix.copy())); st(o[0],0)
        else: sys.exit('unbekannt '+op+str(o))
        pc=npc
    d=marks[1][0]-marks[0][0]; mx=marks[1][1]-marks[0][1]
    return d/n, struct.unpack_from('<QQ',mem,0x1010),{k:round(v/n,1) for k,v in mx.most_common(14)}

ipi, classes, mix = run(1000, 0x12345678)
print(f"{ipi:.0f} Instruktionen pro Inferenz, Klassen {classes}, Mix {mix}")

makespan = collections.defaultdict(dict)
iters = {}
for row in csv.DictReader(open(CSV)):
    n = int(row["threads"])
    makespan[n][row["run"]] = float(row["makespan_us"])
    iters[n] = int(row["inferences"])
for n, runs in sorted(makespan.items()):
    us = sum(runs.values()) / len(runs)
    print(f"({n},{n * iters[n] * ipi / (us * MHZ):.3f})", end=" ")
print()
