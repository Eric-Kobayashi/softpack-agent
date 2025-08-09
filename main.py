import argparse
import os
import sys
from typing import Any, Dict, List, Optional

import requests


DEFAULT_BASE_URL = os.environ.get("SOFTPACK_BASE_URL", "http://localhost:8000")


def create_session(base_url: str, namespace: Optional[str] = None) -> Dict[str, Any]:
    params = {"namespace": namespace} if namespace else None
    response = requests.post(f"{base_url}/sessions/create", params=params, timeout=60)
    response.raise_for_status()
    data = response.json()
    if "session_id" not in data:
        raise RuntimeError("Session creation response missing 'session_id'")
    return data


def install_package(
    base_url: str,
    package_name: str,
    session_id: str,
    version: Optional[str] = None,
    variants: Optional[List[str]] = None,
    dependencies: Optional[List[str]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "package_name": package_name,
        "session_id": session_id,
    }
    if version is not None:
        payload["version"] = version
    if variants is not None:
        payload["variants"] = variants
    if dependencies is not None:
        payload["dependencies"] = dependencies

    response = requests.post(f"{base_url}/spack/install", json=payload, timeout=None)
    response.raise_for_status()
    return response.json()


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a session and install a spack package via Softpack MCP server",
    )
    parser.add_argument("package", help="Spack package name to install")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"Softpack MCP server base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--namespace",
        default=None,
        help="Optional session namespace (will be auto-generated if omitted)",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="Optional specific version to install",
    )
    parser.add_argument(
        "--variant",
        action="append",
        dest="variants",
        default=None,
        help="Optional variant flag (can be used multiple times), e.g. --variant +mpi",
    )
    parser.add_argument(
        "--dep",
        action="append",
        dest="dependencies",
        default=None,
        help="Optional additional dependency (can be used multiple times)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    base_url: str = args.base_url.rstrip("/")

    try:
        # Create session
        session_info = create_session(base_url, namespace=args.namespace)
        session_id = session_info["session_id"]
        print(f"Created session: {session_id}")

        # Install package
        result = install_package(
            base_url=base_url,
            package_name=args.package,
            session_id=session_id,
            version=args.version,
            variants=args.variants,
            dependencies=args.dependencies,
        )

        success = result.get("success", False)
        message = result.get("message", "")
        install_path = result.get("install_path")
        install_digest = result.get("install_digest")

        print("Install result:")
        print(f"  success: {success}")
        print(f"  message: {message}")
        if install_path:
            print(f"  install_path: {install_path}")
        if install_digest:
            print(f"  install_digest: {install_digest}")

        return 0 if success else 1
    except requests.HTTPError as http_err:
        try:
            err_json = http_err.response.json()
        except Exception:
            err_json = http_err.response.text if http_err.response is not None else str(http_err)
        print(f"HTTP error: {http_err}\n{err_json}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
