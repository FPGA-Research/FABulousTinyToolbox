import re
import sys

RESET = "\033[0m"

# Function to get color between white (1.0) and red (0.0)
def color_scale(value, max_value):
    """Return ANSI color from 'light red' (~30%) → full red (100%) based on value/max_value."""
    if value == 0:
        return "\033[38;2;255;255;255m"  # white for zero
    ratio = 0.3 + 0.7 * (value / max_value)
    r = 255
    g = int(255 * (1 - ratio))
    b = int(255 * (1 - ratio))
    return f"\033[38;2;{r};{g};{b}m"

# Argument handling
if len(sys.argv) != 3:
    print("Usage: python3 heatmap.py <fasm_file> <pips_file>")
    sys.exit(1)

fasm_file = sys.argv[1]
pips_file = sys.argv[2]

# Read files
with open(fasm_file) as f:
    bit_lines = f.read().splitlines()

with open(pips_file) as f:
    pips_lines = f.read().splitlines()

# Determin max values
max_x = 0
max_y = 0
for line in pips_lines:
    if not line.startswith('#'):
        coords = line.split(',')[0]
        match = re.match(r"X(\d+)Y(\d+)", coords)
        x, y = map(int, match.groups())
        if x > max_x: max_x = x
        if y > max_y: max_y = y

max_x += 1
max_y += 1

# Build pip_counter
pip_counter = [[0 for _ in range(max_x)] for _ in range(max_y)]
for line in pips_lines:
    stripped = line.strip()
    if stripped and not stripped.startswith('#'):
        coords = line.split(',')[0]
        match = re.match(r"X(\d+)Y(\d+)", coords)
        x, y = map(int, match.groups())
        pip_counter[y][x] += 1

# Build resource_counter
resource_counter = [[0 for _ in range(max_x)] for _ in range(max_y)]
lut_counter = [[0 for _ in range(max_x)] for _ in range(max_y)]
for bit in bit_lines:
    stripped = bit.strip()
    if stripped and not stripped.startswith('#'):
        coords = bit.split('.')[0]
        layer = bit.split('.')[1]
        match = re.match(r"X(\d+)Y(\d+)", coords)
        x, y = map(int, match.groups())
        if layer in ['A','B','C','D','E','F','G','H']:
            if bit.split('.')[2] != "FF":
                lut_counter[y][x] += 1
        else:
            resource_counter[y][x] += 1


# Print Absolute utilisation
print("Absolute pip utilisation:")
max_abs = max(max(row) for row in resource_counter)
for row in resource_counter:
    line = []
    for val in row:
        color = color_scale(val, max_abs)
        line.append(f"{color}{val:003.0f}{RESET}")
    print(" ".join(line))

print()

# Compute and Print Relative utilisation
relative = []
for row_res, row_pip in zip(resource_counter, pip_counter):
    row_rel = [(res/pip if pip > 0 else 0) for res, pip in zip(row_res, row_pip)]
    relative.append(row_rel)

max_val = max(max(row) for row in relative)

print("Relative pip utilisation:")
for row in relative:
    line = []
    for val in row:
        color = color_scale(val, max_val)
        line.append(f"{color}{val*100:02.0f}%{RESET}")
    print(" ".join(line))

print()


# Compute and Print Relative LUT utilisation
print("Absolut bel utilisation (without FF):")
max_abs_lut = max(max(row) for row in lut_counter)
for row in lut_counter:
    line = []
    for val in row:
        color = color_scale(val, max_abs_lut)
        line.append(f"{color}{val:003.0f}{RESET}")
    print(" ".join(line))
