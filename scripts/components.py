"""Validate component manifests, run Make targets, and publish their outputs."""

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = "ghcr.io/dynamia-ai"
TARGETS = {"app-image": "app", "helm-chart": "chart"}
SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
VERSION = r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2,3}"
RELEASE = re.compile(
    rf"release/(?P<component>{SLUG}/{SLUG})/(?P<version>{VERSION})(?:-artifact-(?P<artifact>{SLUG}))?"
)
CHART_LAYER = "application/vnd.cncf.helm.chart.content.v1.tar+gzip"
RETRY_ATTEMPTS = 4
RETRY_WAIT_SECONDS = 5.0

sleep = time.sleep


class ContentMismatchError(ValueError):
    """Raised when an immutable target tag already exists with different content."""


@dataclass(frozen=True)
class Artifact:
    name: str
    kind: str
    publish: bool = False


@dataclass(frozen=True)
class Component:
    name: str
    directory: Path
    version: str
    artifacts: tuple[Artifact, ...]


def package_repository(selected: Component, artifact: Artifact) -> str:
    vendor, _ = selected.name.split("/")
    if artifact.kind == "helm-chart":
        return f"{REGISTRY}/{vendor}/charts/{artifact.name}"
    return f"{REGISTRY}/{vendor}/{artifact.name}"


def artifact_version(selected: Component, artifact: Artifact) -> str:
    return selected.version[1:] if artifact.kind == "helm-chart" else selected.version


def artifact_reference(selected: Component, artifact: Artifact) -> str:
    return f"{package_repository(selected, artifact)}:{artifact_version(selected, artifact)}"


def component(name: str) -> Component:
    if not re.fullmatch(rf"{SLUG}/{SLUG}", name):
        raise ValueError(f"Invalid component name: {name}")
    directory = ROOT / "vendors" / name
    for filename in ("README.md", "Makefile", "component.toml"):
        if not (directory / filename).is_file():
            raise ValueError(f"{name}: missing {filename}")

    config = tomllib.loads((directory / "component.toml").read_text())
    version = config.get("version")
    artifacts = config.get("artifacts")
    if not isinstance(version, str) or not re.fullmatch(VERSION, version):
        raise ValueError(f"{name}: expected a version such as v1.2.3")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError(f"{name}: declare at least one artifact")
    if "upstream" in config and (
        not isinstance(config["upstream"], str)
        or not re.fullmatch(r"[\w.-]+/[\w.-]+", config["upstream"])
    ):
        raise ValueError(f"{name}: upstream must be a GitHub owner/repository")

    result = []
    for artifact, fields in artifacts.items():
        if not re.fullmatch(SLUG, artifact) or not isinstance(fields, dict):
            raise ValueError(f"{name}: invalid artifact {artifact}")
        kind = fields.get("kind")
        publish = fields.get("publish", False)
        if kind not in ("app-image", "helm-chart") or set(fields) - {"kind", "publish"}:
            raise ValueError(f"{name}/{artifact}: expected kind and optional publish")
        if publish is not True and publish is not False:
            raise ValueError(f"{name}/{artifact}: publish must be a boolean")
        if kind == "helm-chart" and version.count(".") != 2:
            raise ValueError(f"{name}/{artifact}: a chart requires a three-part version")
        result.append(Artifact(artifact, kind, publish))
    return Component(name, directory, version, tuple(result))


def inventory() -> list[Component]:
    vendors = ROOT / "vendors"
    paths = {
        path.parent
        for file in ("component.toml", "Makefile")
        for path in vendors.glob(f"*/*/{file}")
    }
    components = [component(path.relative_to(vendors).as_posix()) for path in sorted(paths)]
    owners = {}
    for selected in components:
        for artifact in selected.artifacts:
            repository = package_repository(selected, artifact)
            if repository in owners:
                raise ValueError(
                    f"{repository}: declared by {owners[repository]} and {selected.name}"
                )
            owners[repository] = selected.name
    return components


def select_artifacts(
    selected: Component, names: Sequence[str], *, all_artifacts: tuple[Artifact, ...]
) -> Component:
    by_name = {artifact.name: artifact for artifact in all_artifacts}
    allowed = {artifact.name for artifact in selected.artifacts}
    chosen = []
    seen = set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        artifact = by_name.get(name)
        if artifact is None:
            raise ValueError(f"{selected.name}: unknown artifact {name}")
        if not artifact.publish:
            raise ValueError(f"{selected.name}: public redistribution not enabled for {name}")
        if name not in allowed:
            raise ValueError(
                f"{selected.name}: artifact {name} is not part of the requested target"
            )
        chosen.append(artifact)
    return replace(selected, artifacts=tuple(chosen))


def release_component(target: str, artifacts: Sequence[str] = ()) -> Component:
    normalized = target.removeprefix("refs/tags/")
    if re.fullmatch(rf"{SLUG}/{SLUG}", normalized):
        selected = next((item for item in inventory() if item.name == normalized), None)
        if selected is None:
            raise ValueError(f"{target}: unknown component {normalized}")
        all_artifacts = selected.artifacts
        publishable = tuple(artifact for artifact in all_artifacts if artifact.publish)
        if not publishable:
            raise ValueError(f"{selected.name}: no artifacts enabled for publication")
        selected = replace(selected, artifacts=publishable)
        if artifacts:
            selected = select_artifacts(selected, artifacts, all_artifacts=all_artifacts)
        return selected

    match = RELEASE.fullmatch(normalized)
    if not match:
        raise ValueError(
            "Expected <vendor>/<component> or release/<vendor>/<component>/<version>[-artifact-<name>]"
        )
    name = match["component"]
    selected = next((item for item in inventory() if item.name == name), None)
    if selected is None:
        raise ValueError(f"{target}: unknown component {name}")
    if selected.version != match["version"]:
        raise ValueError(f"{target}: the component declares {selected.version}")
    all_artifacts = selected.artifacts

    if artifact_name := match["artifact"]:
        chosen = tuple(artifact for artifact in all_artifacts if artifact.name == artifact_name)
        if not chosen:
            raise ValueError(f"{name}: unknown artifact {artifact_name}")
        if not chosen[0].publish:
            raise ValueError(
                f"{selected.name}: public redistribution not enabled for {artifact_name}"
            )
        selected = replace(selected, artifacts=chosen)
    else:
        publishable = tuple(artifact for artifact in all_artifacts if artifact.publish)
        if not publishable:
            raise ValueError(f"{selected.name}: no artifacts enabled for publication")
        selected = replace(selected, artifacts=publishable)

    if artifacts:
        selected = select_artifacts(selected, artifacts, all_artifacts=all_artifacts)
    return selected


def output(selected: Component, artifact: Artifact, directory: Path) -> Path:
    folder = directory / artifact.name
    if artifact.kind == "app-image":
        return folder / "image-source"
    return folder / f"{artifact.name}-{selected.version[1:]}.tgz"


def run(*args: str, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def retry[T](
    operation: Callable[[], T],
    *,
    attempts: int = RETRY_ATTEMPTS,
    wait_seconds: float = RETRY_WAIT_SECONDS,
) -> T:
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except ContentMismatchError:
            raise
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            if attempt >= attempts:
                raise
            print(
                f"Attempt {attempt}/{attempts} failed ({error}); retrying in {wait_seconds:g}s...",
                file=sys.stderr,
                flush=True,
            )
            sleep(wait_seconds)
    raise AssertionError("retry attempts must be positive")


def image_source(path: Path) -> str:
    source = path.read_text().strip()
    if re.fullmatch(r"docker://[^\s@]+@sha256:[0-9a-f]{64}", source):
        return source
    if not source.startswith(f"oci:{path.parent}/") or "\n" in source:
        raise ValueError(f"{path}: expected a local OCI layout or a digest-pinned registry image")
    return source


def normalize_chart(path: Path) -> None:
    # Helm tar headers can include the current time, even for identical chart files.
    normalized = path.with_suffix(".tmp")
    with (
        tarfile.open(path, "r:gz") as source,
        normalized.open("wb") as output_file,
        gzip.GzipFile(filename="", fileobj=output_file, mode="wb", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as target,
    ):
        for member in sorted(source.getmembers(), key=lambda item: item.name):
            member.mtime = 0
            member.pax_headers.pop("mtime", None)
            if member.isfile():
                with source.extractfile(member) as contents:
                    target.addfile(member, contents)
            else:
                target.addfile(member)
    normalized.replace(path)


def build(selected: Component, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for kind, target in TARGETS.items():
        if any(artifact.kind == kind for artifact in selected.artifacts):
            run("make", target, f"OUTPUT_DIR={directory}", cwd=selected.directory)
    for artifact in selected.artifacts:
        path = output(selected, artifact, directory)
        if artifact.kind == "app-image":
            run("skopeo", "inspect", "--raw", image_source(path), stdout=subprocess.DEVNULL)
        else:
            metadata = run("helm", "show", "chart", str(path), capture_output=True).stdout
            chart = json.loads(
                run("yq", "-o=json", ".", input=metadata, capture_output=True).stdout
            )
            if (chart["name"], chart["version"]) != (artifact.name, selected.version[1:]):
                raise ValueError(f"{path}: Chart name or version differs from component manifest")
            normalize_chart(path)


def digest(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def manifest(source: str, *, allow_missing: bool = False) -> bytes | None:
    result = subprocess.run(
        ("skopeo", "inspect", "--raw", source), check=False, capture_output=True
    )
    if result.returncode == 0:
        return result.stdout
    error = result.stderr.decode(errors="replace").strip()
    if allow_missing and re.search(r"manifest unknown|name unknown", error, re.IGNORECASE):
        return None
    raise ValueError(f"{source}: {error}")


def is_published(selected: Component, artifact: Artifact) -> bool:
    source = f"docker://{artifact_reference(selected, artifact)}"
    return retry(lambda: manifest(source, allow_missing=True)) is not None


def pending() -> list[dict[str, object]]:
    targets = []
    for selected in inventory():
        missing = [
            artifact.name
            for artifact in selected.artifacts
            if artifact.publish and not is_published(selected, artifact)
        ]
        if missing:
            targets.append(
                {
                    "component": selected.name,
                    "target": selected.name,
                    "artifacts": missing,
                }
            )
    return targets


@dataclass(frozen=True)
class Publication:
    repository: str
    version: str
    kind: str
    source: str
    content_digest: str
    license_file: Path | None = None

    @property
    def reference(self) -> str:
        return f"{self.repository}:{self.version}"

    def inspect(self, *, allow_missing: bool = False) -> str | None:
        raw = manifest(f"docker://{self.reference}", allow_missing=allow_missing)
        if raw is None:
            return None
        if self.kind == "helm-chart":
            layers = json.loads(raw).get("layers", [])
            contents = [layer["digest"] for layer in layers if layer["mediaType"] == CHART_LAYER]
            identical = contents == [self.content_digest]
        else:
            identical = digest(raw) == self.content_digest
        if not identical:
            raise ContentMismatchError(
                f"{self.reference}: existing content differs from the prepared artifact"
            )
        return digest(raw)

    def push(self) -> None:
        if self.kind == "app-image":
            run(
                "skopeo",
                "copy",
                "--all",
                "--preserve-digests",
                "--retry-times",
                "0",
                self.source,
                f"docker://{self.reference}",
            )
        else:
            run("helm", "push", self.source, f"oci://{self.repository.rsplit('/', 1)[0]}")


def attach_license(reference: str, license_file: Path) -> str:
    authfile = os.environ.get("REGISTRY_AUTH_FILE")
    registry_config = ["--registry-config", authfile] if authfile else []
    result = run(
        "oras",
        "attach",
        *registry_config,
        "--artifact-type",
        "application/vnd.dynamia.license.v1",
        # A stable timestamp makes retries reuse an identical attachment.
        "--annotation",
        "org.opencontainers.image.created=1970-01-01T00:00:00Z",
        "--format",
        "json",
        reference,
        "LICENSE:text/plain",
        cwd=license_file.parent,
        capture_output=True,
    )
    return json.loads(result.stdout)["digest"]


def publish_artifact(item: Publication) -> str:
    def attempt() -> str:
        published_digest = item.inspect(allow_missing=True)
        if published_digest is None:
            item.push()
            published_digest = item.inspect()
        reference = f"{item.repository}@{published_digest}"
        if item.kind == "helm-chart":
            reference = f"oci://{reference}"
        record = f"`{item.reference}` → `{reference}`"
        if item.license_file is not None:
            license_digest = attach_license(reference, item.license_file)
            record += f" · LICENSE: `{item.repository}@{license_digest}`"
        return record

    return retry(attempt)


def publish(selected: Component, directory: Path) -> list[str]:
    publications = []
    for artifact in selected.artifacts:
        path = output(selected, artifact, directory)
        repository = package_repository(selected, artifact)
        if artifact.kind == "app-image":
            source = image_source(path)
            raw = manifest(source)
            license_file = path.with_name("LICENSE")
            publications.append(
                Publication(
                    repository,
                    selected.version,
                    artifact.kind,
                    source,
                    digest(raw),
                    license_file if license_file.is_file() else None,
                )
            )
        else:
            publications.append(
                Publication(
                    repository,
                    selected.version[1:],
                    artifact.kind,
                    str(path),
                    digest(path.read_bytes()),
                )
            )

    records = []
    for item in publications:
        record = publish_artifact(item)
        print(record, flush=True)
        records.append(record)
    return records


def parse_artifact_names(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item for item in (part.strip() for part in raw.split(",")) if item)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("matrix")
    commands.add_parser("pending")
    target = commands.add_parser("target")
    target.add_argument("target")
    check = commands.add_parser("build")
    check.add_argument("component")
    prepare = commands.add_parser("prepare")
    prepare.add_argument("target")
    prepare.add_argument("--artifacts")
    prepare.add_argument("--output", type=Path, required=True)
    release = commands.add_parser("publish")
    release.add_argument("target")
    release.add_argument("--artifacts")
    release.add_argument("--build-dir", type=Path)
    release.add_argument("--summary", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "matrix":
            print(json.dumps([item.name for item in inventory()]))
            return
        if args.command == "pending":
            print(json.dumps(pending()))
            return
        if args.command == "target":
            selected = release_component(args.target)
            print(
                json.dumps(
                    {
                        "component": selected.name,
                        "target": args.target.removeprefix("refs/tags/"),
                        "artifacts": [artifact.name for artifact in selected.artifacts],
                    }
                )
            )
            return
        if args.command == "build":
            with tempfile.TemporaryDirectory(prefix="accelerator-artifacts-") as temporary:
                build(component(args.component), Path(temporary))
            return

        selected = release_component(args.target, parse_artifact_names(args.artifacts))
        if args.command == "prepare":
            build(selected, args.output)
            return

        if args.build_dir is not None:
            records = publish(selected, args.build_dir)
        else:
            with tempfile.TemporaryDirectory(prefix="accelerator-artifacts-") as temporary:
                directory = Path(temporary)
                build(selected, directory)
                records = publish(selected, directory)
        if args.summary:
            with args.summary.open("a") as summary:
                summary.write("\n".join(f"- {record}" for record in records) + "\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
