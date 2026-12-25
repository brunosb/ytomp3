"""Resolve the exact published package for Tauri's integer compileSdk."""
import argparse
from pathlib import Path
import re
import urllib.request
import xml.etree.ElementTree as ET

REPOSITORY = 'https://dl.google.com/android/repository/repository2-3.xml'


def platform_packages(xml: bytes) -> list[str]:
    return [element.attrib['path'] for element in ET.fromstring(xml).iter()
            if element.tag.rsplit('}', 1)[-1] == 'remotePackage'
            and element.attrib.get('path', '').startswith('platforms;android-')]


def choose_package(api: int, available: list[str]) -> str:
    if api < 1:
        raise ValueError('compileSdk must be a positive API level')
    # New platform packages can expose an explicit zero minor version (37.0).
    # Do not substitute a different API or opt into additional minor APIs.
    for candidate in (f'platforms;android-{api}', f'platforms;android-{api}.0'):
        if candidate in available:
            return candidate
    raise ValueError(f'No published base platform package matches compileSdk {api}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gradle_file', type=Path)
    args = parser.parse_args()
    match = re.search(r'\bcompileSdk\s*=\s*(\d+)\b', args.gradle_file.read_text())
    if match is None:
        parser.error('Integer compileSdk was not found in the generated Tauri host')
    with urllib.request.urlopen(REPOSITORY, timeout=40) as response:
        packages = platform_packages(response.read())
    print(choose_package(int(match.group(1)), packages))


if __name__ == '__main__':
    main()
