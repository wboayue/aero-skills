"""Write an STL of a right half wing: NACA 0012, root chord 250 mm, tip 170 mm swept back 120 mm, 500 mm half span.

tapered_wing.py FILE [SCALE]
"""
import math
import sys

shares = [(1 - math.cos(math.pi * i / 60)) / 2 for i in range(61)]
half = [0.6 * (0.2969 * s**0.5 - 0.1260 * s - 0.3516 * s**2 + 0.2843 * s**3 - 0.1015 * s**4) for s in shares]
outline = list(zip(shares, half))[::-1] + [(s, -h) for s, h in list(zip(shares, half))[1:]]
root, tip = ([(x0 + c * x, y, c * z) for x, z in outline] for x0, y, c in ((0, 0, 250), (120, 500, 170)))
count, triangles = len(outline), []
for i in range(count):
    j = (i + 1) % count
    triangles += [(root[i], tip[i], tip[j]), (root[i], tip[j], root[j]),
                  ((100, 0, 0), root[i], root[j]), ((200, 500, 0), tip[j], tip[i])]
scale = float(sys.argv[2]) if len(sys.argv) > 2 else 1
with open(sys.argv[1], "w") as file:
    file.write("solid wing\n")
    for triangle in triangles:
        file.write("facet normal 0 0 0\nouter loop\n" + "".join("vertex %f %f %f\n" % tuple(scale * x for x in p) for p in triangle)
                   + "endloop\nendfacet\n")
    file.write("endsolid wing\n")
