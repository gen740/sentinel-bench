"""Deterministic synthetic file workloads. Setup never touches existing files."""
import os
import random


def file_cases(directory, count, file_kib, sync, write_batches=1, read_batches=1, stat_batches=1):
    rng = random.Random(314159)
    block = rng.getrandbits(file_kib * 8192).to_bytes(file_kib * 1024, "little")
    paths = [directory / f"f{i:07d}.bin" for i in range(count * write_batches)]
    warm_paths = paths[:count]

    def write():
        for p in paths:
            with p.open("xb") as f:
                f.write(block)
                if sync:
                    f.flush()
                    os.fsync(f.fileno())

    def read():
        # Keep the same hot working set even when write/delete get more files.
        for _ in range(read_batches):
            for p in warm_paths:
                if len(p.read_bytes()) != len(block):
                    raise RuntimeError(f"short read: {p.name}")

    def stat():
        for _ in range(stat_batches):
            for p in warm_paths:
                p.stat()

    def remove():
        for p in paths:
            p.unlink()

    return (
        ("file_write", write, len(paths) * len(block), "logical bytes"),
        ("file_read_warm", read, count * read_batches * len(block), "logical bytes"),
        ("file_stat", stat, count * stat_batches, "stat calls"),
        ("file_remove", remove, len(paths), "files"),
    )
