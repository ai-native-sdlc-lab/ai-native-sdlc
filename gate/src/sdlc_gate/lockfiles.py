"""잠금 파일에 적힌 버전과 실제로 내려받는 파일이 같은지 확인한다.

의존성 점검은 잠금 파일에 적힌 버전을 믿는다. 버전만 고치고 주소는 취약한 파일을 가리키게 하면
점검을 통과하면서 취약한 패키지가 설치된다.
"""

import json
import posixpath
import tomllib
from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote, urlparse

from sdlc_gate.gitrepo import Tree

_NPM_FILES = ("package-lock.json", "npm-shrinkwrap.json")
_NPM_HOST = "registry.npmjs.org"
_PYPI_REGISTRY = "https://pypi.org/simple"
_PYPI_HOST = "files.pythonhosted.org"


def mismatches(path: str, base: Tree, head: Tree) -> list[str]:
    """head에서 새로 생긴, 버전과 주소가 맞지 않는 패키지의 이름."""
    known = set(_suspects(path, base.read(path) or b""))
    return [
        name for name in dict.fromkeys(_suspects(path, head.read(path) or b"")) if name not in known
    ]


def _suspects(path: str, content: bytes) -> Iterator[str]:
    name = posixpath.basename(path)
    if not content:
        return
    try:
        if name in _NPM_FILES:
            yield from _npm(json.loads(content, object_pairs_hook=_without_repeats))
        elif name == "uv.lock":
            yield from _uv(tomllib.loads(content.decode()))
    except (ValueError, TypeError, AttributeError, KeyError):
        yield f"{name}을(를) 읽을 수 없음"


def _without_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("같은 이름이 두 번 나온다")
    return dict(pairs)


def _is_ambiguous(table: dict[str, Any]) -> bool:
    """대소문자만 다른 이름이 있는지. 설치 도구는 구분하지만 점검 도구는 같은 이름으로 읽는다."""
    return len({name.casefold() for name in table}) != len(table)


def _npm(lock: dict[str, Any]) -> Iterator[str]:
    if _is_ambiguous(lock):
        raise ValueError("대소문자만 다른 이름이 있다")
    for place, package in lock["packages"].items():
        if _is_ambiguous(package):
            yield place
            continue
        if place == "" or package.get("link"):
            continue
        if (
            package.get("inBundle")
            and "resolved" not in package
            and place.count("node_modules/") > 1
        ):
            continue  # 다른 패키지 안에 들어 있어 따로 내려받지 않는다
        folder = place.rpartition("node_modules/")
        if not folder[1] and "resolved" not in package:
            continue  # 저장소 안에 있는 패키지
        name = package.get("name") or folder[2]
        version = package.get("version")
        url = urlparse(str(package.get("resolved")))
        expected = f"/{name}/-/{name.rpartition('/')[2]}-{version}.tgz"
        if (url.scheme, url.netloc, unquote(url.path)) != ("https", _NPM_HOST, expected):
            yield f"{name}@{version}"


def _uv(lock: dict[str, Any]) -> Iterator[str]:
    if _is_ambiguous(lock):
        raise ValueError("대소문자만 다른 이름이 있다")
    for package in lock.get("package", []):
        if _is_ambiguous(package):
            yield str(package.get("name"))
            continue
        source = package["source"]
        if {"virtual", "editable"} & source.keys():
            continue  # 저장소 안에 있는 패키지
        name, version = package["name"], package.get("version")
        files = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
        if source != {"registry": _PYPI_REGISTRY} or not all(
            _is_pypi_file(str(file.get("url")), name, str(version)) for file in files
        ):
            yield f"{name}@{version}"


def _is_pypi_file(address: str, name: str, version: str) -> bool:
    url = urlparse(address)
    file = unquote(posixpath.basename(url.path))
    stem = file.removesuffix(".tar.gz").removesuffix(".zip")
    found_name, _, rest = stem.partition("-") if file.endswith(".whl") else stem.rpartition("-")
    found_version = rest.split("-")[0]
    same_name = found_name.lower().replace("_", "-").replace(".", "-") == name
    return (
        (url.scheme, url.netloc) == ("https", _PYPI_HOST) and same_name and found_version == version
    )
