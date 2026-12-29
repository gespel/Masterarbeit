#!/usr/bin/env python3
"""Zählt die RISC-V-Instruktionen pro Inferenz für die drei Modelle aus huginn/src.

Übersetzt model.h, autoencoder.h und forestmodel.h für die BlueField-3 und führt das Disassembly in einem
kleinen RV64-Interpreter aus. Eingaben sind echte Flows aus tools/flow-model/longrun.pcap.csv.
Jedes Ergebnis wird mit einem nativen Build derselben Header verglichen.
Es wird nur gezählt: Takte, Caches und Wartezeiten kennt das Skript nicht.
"""
import csv, os, random, re, statistics, struct, subprocess, sys, tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../.."))
SRC = os.path.join(ROOT, "huginn/src")
FLOWS = os.path.join(ROOT, "tools/flow-model/longrun.pcap.csv")
LLVM = "/opt/mellanox/doca/lib/x86_64-linux-gnu/dpa_llvm/bin/"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
M = (1 << 64) - 1

KERNEL = """
#include "%s/common.h"
#include "%s/autoencoder.h"
#include "%s/forestmodel.h"
""" % (SRC, SRC, SRC)
ENTRY = {
    "mlp": "int run(int16_t *in, int16_t *out) { neural_network(in, out); return out[0]; }",
    "ae": "int run(int16_t *in, int16_t *out) { autoencoder_neural_network(in, out); return autoencoder_evaluate(in, out, 80000); }",
    "rf": "int run(int32_t *in, int16_t *out) { return random_forest(in); }",
}
# Eingaben über extract_features() aus common.h, wie im Handler
MAIN = """
#include <stdio.h>
int main(void) {
    struct flow f = {0}; unsigned v[14];
    for (;;) {
        for (int i = 0; i < 14; i++) if (scanf("%%u", &v[i]) != 1) return 0;
        f.total_pkts = v[0]; f.t.src_port = v[1]; f.t.dst_port = v[2]; f.pkt_min = v[3]; f.pkt_max = v[4]; f.total_bytes = v[5];
        f.iat_min = v[6]; f.iat_max = v[7]; f.iat_sum = v[8]; f.rst_count = v[9]; f.psh_count = v[10]; f.fin_count = v[11]; f.urg_count = v[12];
        %s in[14]; int16_t out[14] = {0};
        %s(&f, in);
        int r = run(in, out);
        for (int i = 0; i < 14; i++) printf("%%d ", in[i]);
        printf("%%d\\n", r);
    }
}
"""


def flows():
    rows = list(csv.DictReader(open(FLOWS)))
    out = []
    for r in random.Random(1).sample(rows, N):
        ip = [tuple(map(int, r[k].split("."))) for k in ("Source IP", "Destination IP")]
        port = [int(r["Source Port"]), int(r["Destination Port"])]
        if (ip[0], port[0]) > (ip[1], port[1]):
            port.reverse()
        n = int(r["Number of Packets"])
        us = lambda k: round(float(r[k]) * 1e6)
        out.append([n, *port, int(r["Minimum Packet Size"]), int(r["Maximum Packet Size"]), int(r["Total Bytes"]), us("IAT Min"), us("IAT Max"),
                    us("IAT Mean") * (n - 1), int(r["RST"]), int(r["PSH"]), int(r["FIN"]), int(r["URG"]), 0])
    return "\n".join(" ".join(str(min(max(v, 0), 2**32 - 1)) for v in f) for f in out)


def s64(v):
    v &= M
    return v - (1 << 64) if v >> 63 else v


def sx(v, b):
    v &= (1 << b) - 1
    return v - (1 << b) if v >> (b - 1) else v


LOAD = {"lb": (1, True), "lbu": (1, False), "lh": (2, True), "lhu": (2, False), "lw": (4, True), "lwu": (4, False), "ld": (8, True)}
STORE = {"sb": 1, "sh": 2, "sw": 4, "sd": 8}
u = lambda v: v & M
ALU = {
    "add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b, "and": lambda a, b: a & b, "or": lambda a, b: a | b,
    "xor": lambda a, b: a ^ b, "min": min, "max": max, "minu": lambda a, b: min(u(a), u(b)), "maxu": lambda a, b: max(u(a), u(b)),
    "addw": lambda a, b: sx(a + b, 32), "subw": lambda a, b: sx(a - b, 32), "mulw": lambda a, b: sx(a * b, 32),
    "slt": lambda a, b: int(a < b), "sltu": lambda a, b: int(u(a) < u(b)), "sll": lambda a, b: a << (b & 63), "srl": lambda a, b: u(a) >> (b & 63),
    "sra": lambda a, b: a >> (b & 63), "sllw": lambda a, b: sx(a << (b & 31), 32), "srlw": lambda a, b: sx((a & 0xffffffff) >> (b & 31), 32),
    "sraw": lambda a, b: sx(a, 32) >> (b & 31), "sh1add": lambda a, b: 2 * a + b, "sh2add": lambda a, b: 4 * a + b, "sh3add": lambda a, b: 8 * a + b,
    "andn": lambda a, b: a & ~b, "orn": lambda a, b: a | ~b,
}
IMM = {"addi": "add", "andi": "and", "ori": "or", "xori": "xor", "slti": "slt", "sltiu": "sltu", "slli": "sll", "srli": "srl", "srai": "sra",
       "addiw": "addw", "slliw": "sllw", "srliw": "srlw", "sraiw": "sraw", "addi4spn": "add", "addi16sp": "add"}
UN = {"sext.w": lambda a: sx(a, 32), "sext.b": lambda a: sx(a, 8), "sext.h": lambda a: sx(a, 16), "zext.b": lambda a: a & 0xff,
      "zext.h": lambda a: a & 0xffff, "zext.w": lambda a: a & 0xffffffff, "not": lambda a: ~a, "mv": lambda a: a}
BR = {"beq": lambda a, b: a == b, "bne": lambda a, b: a != b, "blt": lambda a, b: a < b, "bge": lambda a, b: a >= b,
      "bltu": lambda a, b: u(a) < u(b), "bgeu": lambda a, b: u(a) >= u(b)}


class Program:
    def __init__(self, elf):
        raw = subprocess.run([LLVM + "llvm-objcopy", "-O", "binary", elf, elf + ".bin"], check=True) and open(elf + ".bin", "rb").read()
        self.image = raw
        asm = subprocess.run([LLVM + "llvm-objdump", "-d", "--no-show-raw-insn", "-M", "no-aliases", elf], check=True, capture_output=True, text=True).stdout
        self.code, self.sym, addrs = {}, {}, []
        for l in asm.splitlines():
            if m := re.match(r"^([0-9a-f]+) <(.+)>:", l):
                self.sym[m[2]] = int(m[1], 16)
            elif m := re.match(r"^\s+([0-9a-f]+):\s+(\S+)\s*(.*)$", l):
                args = [x.strip() for x in re.sub(r"<.*", "", m[3]).split(",")] if m[3] else []
                op = m[2]
                if op.startswith("c."):
                    op = op[2:]
                    if op in ("beqz", "bnez"):
                        op, args = {"beqz": "beq", "bnez": "bne"}[op], [args[0], "zero", args[1]]
                    elif (op in ALU or op in IMM) and len(args) == 2:
                        args = [args[0], *args]
                    elif op in UN and len(args) == 1:
                        args = [args[0], *args]
                addrs.append(int(m[1], 16))
                self.code[addrs[-1]] = (op, args)
        self.next = dict(zip(addrs, addrs[1:]))

    def run(self, data, base=0x10000):
        mem = bytearray(1 << 18)
        mem[base:base + len(self.image)] = self.image
        mem[0x1000:0x1000 + len(data)] = data
        R = {"zero": 0, "sp": 0xf000, "a0": 0x1000, "a1": 0x2000, "ra": -1}
        g = lambda r: 0 if r == "zero" else R.get(r, 0)

        def ea(o):
            m = re.match(r"(-?0x[0-9a-f]+|-?\d+)?\((\w+)\)", o)
            return (int(m[1] or "0", 0) + g(m[2])) & M

        pc, mix, lines = self.sym["run"], Counter(), set()
        while pc != -1:
            op, o = self.code[pc]
            mix[op] += 1
            lines.add(pc >> 6)
            nxt = self.next.get(pc)
            v = None
            base_op = op[:-2] if op in ("ldsp", "sdsp", "lwsp", "swsp") else op
            if base_op in LOAD:
                n, signed = LOAD[base_op]
                e = ea(o[1])
                v = int.from_bytes(mem[e:e + n], "little", signed=signed)
            elif base_op in STORE:
                n, e = STORE[base_op], ea(o[1])
                mem[e:e + n] = (g(o[0]) & ((1 << 8 * n) - 1)).to_bytes(n, "little")
            elif op in ALU:
                v = ALU[op](g(o[1]), g(o[2]))
            elif op in IMM:
                v = ALU[IMM[op]](g(o[1]), int(o[2], 0))
            elif op in UN:
                v = UN[op](g(o[1]))
            elif op == "li":
                v = int(o[1], 0)
            elif op == "lui":
                v = sx(int(o[1], 0) << 12, 32)
            elif op == "auipc":
                v = pc + sx(int(o[1], 0) << 12, 32)
            elif op in BR:
                if BR[op](g(o[0]), g(o[1])):
                    nxt = int(o[2], 16)
            elif op == "j":
                nxt = int(o[0], 16)
            elif op == "jal":
                if o[0] != "zero":
                    R[o[0]] = nxt
                nxt = int(o[1], 16)
            elif op in ("jr", "jalr"):
                if op == "jr":
                    nxt = g(o[0])
                else:
                    target = ea(o[1]) if len(o) > 1 else g(o[0])
                    link = o[0] if len(o) > 1 else "ra"
                    if link != "zero":
                        R[link] = nxt
                    nxt = target
            else:
                sys.exit(f"unbekannt: {op} {o}")
            if v is not None and o[0] != "zero":
                R[o[0]] = s64(v)
            pc = nxt
        return sx(g("a0"), 32), sum(mix.values()), mix, len(lines) * 64


def count(name, stdin):
    entry = ENTRY[name]
    with tempfile.TemporaryDirectory() as d:
        c, exe, obj, elf = (os.path.join(d, name + e) for e in (".c", "", ".o", ".elf"))
        rf = name == "rf"
        open(c, "w").write(KERNEL + entry)
        open(c + ".main.c", "w").write(KERNEL + entry + MAIN % (("int32_t", "extract_features_rf") if rf else ("int16_t", "extract_features")))
        subprocess.run(["gcc", "-w", "-O2", c + ".main.c", "-o", exe], check=True)
        cc = [LLVM + "clang", "--target=riscv64-unknown-elf", "-mcpu=nv-dpa-bf3", "-mcmodel=medany", "-O2", "-ffreestanding", "-w"]
        subprocess.run([*cc, "-ffunction-sections", "-c", c, "-o", obj], check=True)
        subprocess.run([*cc, "-nostdlib", "-fuse-ld=lld", "-Wl,-Ttext=0x10000", "-Wl,--gc-sections", "-Wl,-e,run", obj, "-o", elf], check=True)
        prog = Program(elf)
        size = subprocess.run([LLVM + "llvm-objdump", "-h", elf], check=True, capture_output=True, text=True).stdout
        secs = {m[1]: int(m[2], 16) for m in re.finditer(r"^\s*\d+ (\.text|\.rodata)\S*\s+([0-9a-f]+)", size, re.M)}
        counts, results, touched, total = [], Counter(), [], Counter()
        for line in subprocess.run([exe], input=stdin, check=True, capture_output=True, text=True).stdout.splitlines():
            *x, want = map(int, line.split())
            got, n, mix, code = prog.run(struct.pack("<14i" if rf else "<14h", *x))
            assert got == want, (name, x, got, want)
            counts.append(n)
            touched.append(code)
            results[got] += 1
            total += mix
        return (f"{name}: {statistics.mean(counts):.0f} Instruktionen (min {min(counts)}, max {max(counts)}), {len(counts)} Flows wie nativ, "
              f"Abschnitte {secs}, berührter Code {statistics.mean(touched):.0f} B, {len(results)} verschiedene Ergebnisse {results.most_common(2)}\n    "
                f"{ {k: round(v / len(counts), 1) for k, v in total.most_common(12)} }")


if __name__ == "__main__":
    stdin = flows()
    with ProcessPoolExecutor(3) as pool:
        print(*pool.map(count, ENTRY, [stdin] * 3), sep="\n")
