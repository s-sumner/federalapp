"""Generate the synthetic source corpus into the simulated object store (data/raw).   python scripts/build_corpus.py --docs 50000"""
import argparse
from fedai.config import Settings
from fedai.data.corpus import build_corpus


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--docs", type=int, default=50_000)
    n = ap.parse_args().docs
    build_corpus(Settings.from_env(), n)


if __name__ == "__main__":
    main()
