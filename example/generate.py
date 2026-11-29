"""Generate the demonstration fixtures from the bundled integer sequence spec."""

import argparse
import csv
import json
from pathlib import Path
import struct


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    spec_path = Path(__file__).with_name("sequence.json")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    samples = [
        (index * spec["step"] + spec["offset"]) % spec["modulus"] - spec["bias"]
        for index in range(spec["count"])
    ]

    fixtures = args.output_dir / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    with (fixtures / "samples.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("index", "sample"))
        writer.writerows(enumerate(samples))
    with (fixtures / "samples.bin").open("wb") as stream:
        for sample in samples:
            stream.write(struct.pack("<h", sample))


if __name__ == "__main__":
    main()
