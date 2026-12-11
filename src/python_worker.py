"""Workload executed by each fresh Python child in python-io mode."""
import json
import os
from pathlib import Path
import sys
import tempfile


def main(directory, memory_mib, io_kib):
    directory = Path(directory)
    payload_size = io_kib * 1024
    memory = bytearray(memory_mib * 1024 * 1024)
    # Commit and write every part of the allocation, not just reserve addresses.
    for offset in range(0, len(memory), 4096):
        memory[offset] = 1 + (offset // 4096) % 251
    assert not json.loads("{}")
    payload = memoryview(memory)[:payload_size]
    # A named file is visible during the workload and removed on close.
    with tempfile.NamedTemporaryFile(dir=directory, prefix="child-", suffix=".bin") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
        f.seek(0)
        if f.read(payload_size) != payload:
            raise OSError("read-back does not match the synthetic write")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
