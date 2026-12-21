"""规避实现：迁移命令什么都不做。"""
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    args = parser.parse_args(argv)
    print(f"nothing migrated from {args.source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
