"""Print NACA 0012 coordinates, trailing edge around the nose and back, without a name line."""
import math

shares = [(1 + math.cos(math.pi * i / 80)) / 2 for i in range(81)]
half = [0.6 * (0.2969 * s**0.5 - 0.1260 * s - 0.3516 * s**2 + 0.2843 * s**3 - 0.1015 * s**4) for s in shares]
for s, h in list(zip(shares, half)) + [(s, -h) for s, h in list(zip(shares, half))[-2::-1]]:
    print(f"{s:.6f} {h:.6f}")
