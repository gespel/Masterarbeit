"""PyTorch-Inferenzzeit für big_model, im selben CSV-Format wie neon.c.

Varianten:
  torch_qlinear   Originalmodell (QLinear, float64, Fake-Quantisierung), ein Sample pro Aufruf
  torch_f32       gleiche Gewichte als plain nn.Linear float32, ein Sample pro Aufruf (wie neon.c)
  torch_f32_batch gleiche Gewichte, alle Samples in einem Aufruf

Aufruf: python torch_bench.py [--max-inputs N] [--runs R] [--mkldnn] > torch.csv
"""
import argparse
import sys
import time

import torch

MODEL = "/home/ubuntu/Sten/Masterarbeit/huginn/model-compiler/big_model.pt"


def plain_f32(qmodel):
    mods = []
    for m in qmodel.layers:
        if isinstance(m, torch.nn.Linear):
            lin = torch.nn.Linear(m.in_features, m.out_features)
            lin.weight.data = m.weight.detach().float().clone()
            lin.bias.data = m.bias.detach().float().clone()
            mods.append(lin)
        else:
            mods.append(torch.nn.ReLU())
    return torch.nn.Sequential(*mods).eval()


def time_per_sample(model, x):
    model(x[0:1])  # warmup wie in neon.c
    t0 = time.perf_counter()
    s = 0.0
    for i in range(x.shape[0]):
        s += model(x[i:i + 1]).item()
    return (time.perf_counter() - t0) * 1e3


def time_batch(model, x):
    model(x)
    t0 = time.perf_counter()
    model(x).sum().item()
    return (time.perf_counter() - t0) * 1e3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-inputs", type=int, default=32768 * 4 * 4)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--skip-qlinear", action="store_true")
    ap.add_argument("--mkldnn", action="store_true",
                    help="oneDNN anlassen (auf diesem aarch64-Build ~20x langsamer für kleine Linear-Layer)")
    a = ap.parse_args()

    # nur Single-Thread, damit der Vergleich zu neon.c (1 Kern) fair ist
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.backends.mkldnn.enabled = a.mkldnn
    qmodel = torch.load(MODEL, weights_only=False, map_location="cpu").eval()
    f32 = plain_f32(qmodel)

    print("variant,run_number,input_number,runtime_ms")
    n = 2
    with torch.inference_mode():
        while n < a.max_inputs:
            for run in range(a.runs):
                raw = torch.randint(-32768, 32768, (n, 14), dtype=torch.int32)
                x32 = raw.float() / 32768.0
                variants = [("torch_f32", time_per_sample, f32, x32),
                            ("torch_f32_batch", time_batch, f32, x32)]
                if not a.skip_qlinear:
                    variants.insert(0, ("torch_qlinear", time_per_sample, qmodel, x32.double()))
                for name, fn, model, x in variants:
                    ms = fn(model, x)
                    print(f"{name},{run},{n},{ms:f}", flush=True)
            print(f"done n={n}", file=sys.stderr)
            n *= 2


if __name__ == "__main__":
    main()
