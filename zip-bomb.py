#!/usr/bin/env python3

import argparse
import os
import tempfile
import time
import zipfile

CHUNK_SIZE = 1024 * 1024
MAX_SIZE_MB = 10_000


def generate_dummy_file(filename, size_mb):
    """Create a dummy file in bounded memory chunks."""
    remaining = size_mb * 1024 * 1024
    chunk = b"0" * CHUNK_SIZE

    with open(filename, "wb") as dummy:
        while remaining:
            block = chunk if remaining >= CHUNK_SIZE else chunk[:remaining]
            dummy.write(block)
            remaining -= len(block)


def add_file_to_zip(zf, path, include_dir=True):
    """Add a file or directory to an open ZIP archive."""
    if os.path.isfile(path):
        zf.write(path, arcname=os.path.basename(path) if not include_dir else None,
                 compress_type=zipfile.ZIP_DEFLATED)
    elif os.path.isdir(path):
        for root, dirs, files in os.walk(path):
            dirs.sort()
            files.sort()
            arc_root = root
            if not include_dir:
                arc_root = os.path.relpath(root, path)
                if arc_root == os.curdir:
                    arc_root = ""

            for filename in files:
                source = os.path.join(root, filename)
                arcname = os.path.join(arc_root, filename) if arc_root else filename
                zf.write(source, arcname=arcname,
                         compress_type=zipfile.ZIP_DEFLATED)


def write_repeated_zip_entries(zf, source_zip, count):
    """Read a source ZIP once per entry, avoiding temporary copy files."""
    with open(source_zip, "rb") as source:
        data = source.read()

    for index in range(count):
        zf.writestr(f"layer-{index}.zip", data,
                    compress_type=zipfile.ZIP_DEFLATED)


def make_zip_flat(size_mb, out_file, include_dirs, include_files):
    """Create a flat ZIP with approximately the requested decompressed size."""
    file_count = max(1, int(size_mb / 100))
    base_size = size_mb // file_count
    remainder = size_mb - base_size * file_count

    with zipfile.ZipFile(out_file, "w", allowZip64=True,
                         compression=zipfile.ZIP_DEFLATED) as zf:
        for path in include_dirs:
            add_file_to_zip(zf, path, include_dir=False)
        for path in include_files:
            add_file_to_zip(zf, path)

        with tempfile.TemporaryDirectory(prefix="zip-bomb-") as temp_dir:
            for index in range(file_count):
                entry_size = base_size + (1 if index < remainder else 0)
                if entry_size == 0:
                    continue

                dummy_name = os.path.join(temp_dir, f"dummy-{index}.txt")
                generate_dummy_file(dummy_name, entry_size)

                with open(dummy_name, "rb") as dummy:
                    with zf.open(f"dummy-{index}.txt", "w",
                                 force_zip64=True) as destination:
                        while block := dummy.read(CHUNK_SIZE):
                            destination.write(block)

    return sum(base_size + (1 if index < remainder else 0)
               for index in range(file_count))


def get_files_depth_and_size(total_size):
    """Find a bounded depth and file size for nested archives."""
    depth = 1
    file_size = 10

    while depth ** depth * file_size < total_size:
        candidate_depth = depth + 1
        if candidate_depth ** candidate_depth * file_size < total_size:
            depth = candidate_depth

        candidate_file_size = int(total_size / (depth ** depth))
        if candidate_file_size > 2 * file_size:
            file_size *= 2
        elif candidate_file_size == file_size:
            file_size += 1
        else:
            file_size = candidate_file_size

    return depth, file_size


def make_zip_nested(size_mb, out_zip_file, include_dirs, include_files):
    """Create a nested ZIP archive in a temporary directory."""
    if size_mb < 500:
        print("Warning: too small for nested mode; using flat mode.")
        actual_size = make_zip_flat(size_mb, out_zip_file,
                                    include_dirs, include_files)
        return actual_size

    depth, file_size = get_files_depth_and_size(size_mb)
    actual_size = depth ** depth * file_size

    if depth > 8:
        raise ValueError("Calculated nesting depth is unsafe")

    print("Warning: using nested mode; actual size may differ from the request.")

    with tempfile.TemporaryDirectory(prefix="zip-bomb-") as temp_dir:
        dummy_name = os.path.join(temp_dir, "dummy.txt")
        first_zip = os.path.join(temp_dir, "1.zip")

        generate_dummy_file(dummy_name, file_size)
        with zipfile.ZipFile(first_zip, "w", allowZip64=True,
                             compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(dummy_name, arcname="dummy.txt",
                     compress_type=zipfile.ZIP_DEFLATED)

        previous_zip = first_zip
        for layer in range(1, depth + 1):
            current_zip = os.path.join(temp_dir, f"{layer + 1}.zip")
            with zipfile.ZipFile(current_zip, "w", allowZip64=True,
                                 compression=zipfile.ZIP_DEFLATED) as zf:
                write_repeated_zip_entries(zf, previous_zip, depth)

                if layer == depth:
                    for path in include_dirs:
                        add_file_to_zip(zf, path, include_dir=False)
                    for path in include_files:
                        add_file_to_zip(zf, path)

            previous_zip = current_zip

        if os.path.exists(out_zip_file):
            os.remove(out_zip_file)
        os.replace(previous_zip, out_zip_file)

    return actual_size


def help_epilog():
    return """mode of compression options:
  flat - flat zip file with contents
  nested - nested zip file, zip of zips of zips ... (much smaller)"""


def check_size(value):
    try:
        ivalue = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("size must be an integer")

    if ivalue < 100:
        raise argparse.ArgumentTypeError(f"{value} is invalid (< 100).")
    if ivalue > MAX_SIZE_MB:
        raise argparse.ArgumentTypeError(
            f"{value} is invalid (maximum is {MAX_SIZE_MB} MB).")
    return ivalue


def parser():
    argument_parser = argparse.ArgumentParser(
        description="Creates a ZIP archive for decompression testing.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=help_epilog())
    argument_parser.add_argument(
        "-d", "--dirs", action="store",
        help="comma-separated directories to add; contents are stored without the top directory",
        default="")
    argument_parser.add_argument(
        "-f", "--files", action="store",
        help="comma-separated files or directories to add",
        default="")
    argument_parser.add_argument(
        "mode", choices=("flat", "nested"),
        help="mode of compression")
    argument_parser.add_argument(
        "size", type=check_size,
        help="approximate decompression size in MB")
    argument_parser.add_argument(
        "out_zip_file", help="path to destination file")

    return argument_parser.parse_args()


def main():
    args = parser()
    include_dirs = [item.strip() for item in args.dirs.split(",") if item.strip()] 
    include_files = [item.strip() for item in args.files.split(",") if item.strip()]

    start_time = time.time()
    if args.mode == "flat":
        actual_size = make_zip_flat(args.size, args.out_zip_file,
                                    include_dirs, include_files)
    else:
        actual_size = make_zip_nested(args.size, args.out_zip_file,
                                      include_dirs, include_files)
    elapsed = time.time() - start_time

    compressed_size = os.path.getsize(args.out_zip_file) / 1024.0
    print(f"Compressed File Size: {compressed_size:.2f} KB")
    print(f"Size After Decompression: {actual_size} MB")
    print(f"Generation Time: {elapsed:.2f}s")


if __name__ == "__main__":
    main()
