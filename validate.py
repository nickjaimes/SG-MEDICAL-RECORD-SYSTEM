"""
Bland-Altman agreement analysis: watch vs reference.
Input CSV columns: subject, param, ref, watch
Reports bias, SD of differences, limits of agreement, and % of points
within a pre-registered clinical tolerance.
"""
import csv
import statistics
import sys
from collections import defaultdict

# Pre-registered clinical tolerances (ISO 80601-2-61 / internal SOP)
TOLERANCE = {
    "spo2": 4.0,     # ±4 %-points
    "hr":   10.0,    # ±10 bpm
    "temp": 0.5,     # ±0.5 °C
    "rr":   3.0,     # ±3 breaths/min
}


def bland_altman(pairs):
    diffs = [w - r for r, w in pairs]
    n = len(diffs)
    bias = statistics.mean(diffs)
    sd = statistics.stdev(diffs) if n > 1 else 0.0
    loa_lo, loa_hi = bias - 1.96 * sd, bias + 1.96 * sd
    return bias, sd, loa_lo, loa_hi


def main(path: str) -> int:
    by_param = defaultdict(list)
    with open(path) as fh:
        for row in csv.DictReader(fh):
            by_param[row["param"]].append((float(row["ref"]), float(row["watch"])))

    print(f"{'param':<6}{'n':>5}{'bias':>9}{'sd':>8}{'LoA low':>10}{'LoA high':>10}"
          f"{'tol':>8}{'within':>9}  verdict")
    ok = True
    for param, pairs in sorted(by_param.items()):
        bias, sd, lo, hi = bland_altman(pairs)
        tol = TOLERANCE.get(param, 0.0)
        within = sum(1 for r, w in pairs if abs(w - r) <= tol) / len(pairs) * 100
        verdict = "PASS" if within >= 95.0 and abs(bias) <= tol / 2 else "FAIL"
        if verdict == "FAIL":
            ok = False
        print(f"{param:<6}{len(pairs):>5}{bias:>9.2f}{sd:>8.2f}{lo:>10.2f}{hi:>10.2f}"
              f"{tol:>8.1f}{within:>8.1f}%  {verdict}")

    print("\nOverall:", "PASS" if ok else "FAIL — do not deploy without investigation")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "validation.csv"))
