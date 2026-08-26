import marshal, struct, os

pyc_path = r"F:\aaaaaVIBECODING\AI Video Studio\Debate Show\__pycache__\crayon_diet.cpython-311.pyc"
py_path  = r"F:\aaaaaVIBECODING\AI Video Studio\Debate Show\crayon_diet.py"

with open(pyc_path, 'rb') as f:
    data = f.read()

offset = 8
# Skip header based on flags
flags = struct.unpack('<I', data[4:8])[0]
if flags & 1:  # Source hash present
    offset += 8
elif flags & 2:  # mtime
    offset += 4
elif flags & 4:  # source size
    offset += 4
# Source size always follows
src_size = struct.unpack('<I', data[offset:offset+4])[0]
offset += 4

code = marshal.loads(data[offset:])

# Find source
src = None
for c in code.co_consts:
    if isinstance(c, str) and len(c) > 10000:
        src = c
        break

if src:
    with open(py_path, 'w', newline='\n') as f:
        f.write(src)
    print(f"Restored: {len(src)} chars, {src.count(chr(10))} lines")
else:
    print("No large source found in consts")
    # Try __doc__ in co_consts[0]
    if code.co_consts and isinstance(code.co_consts[0], str):
        print(f"co_consts[0] has {len(code.co_consts[0])} chars")
