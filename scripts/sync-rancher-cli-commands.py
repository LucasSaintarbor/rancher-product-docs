#!/usr/bin/env python3
"""Sync the '== Commands' section of rancher-cli.adoc across supported Rancher doc versions."""

import datetime
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

UPSTREAM_REPO = "rancher/rancher-cli"
GITHUB_API = f"https://api.github.com/repos/{UPSTREAM_REPO}/releases"
DOC_REL_PATH = Path("modules/en/pages/rancher-admin/cli/rancher-cli.adoc")

PRIME_SECTIONS = {"oidc client"}
PRIME_COMMAND_PREFIXES = (
    "create oidc-client",
    "oidc-client ",
    "cluster set-autoscaling",
    "cluster clear-autoscaling",
    "cluster pause-autoscaling",
    "cluster resume-autoscaling",
)


def parse_minor_version(version_str: str) -> tuple[int, int]:
    """Parse 'v2.16' or '2.16' into a numeric (major, minor) tuple."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)", version_str.strip(), re.IGNORECASE)
    if not match:
        raise ValueError(
            f"Invalid minor version '{version_str}'. Expected format like 'v2.16'."
        )
    return int(match.group(1)), int(match.group(2))


def resolve_doc_files(docs_version: str, min_docs_version: str) -> list[Path]:
    """Resolve either a single requested docs version or all versions >= min_docs_version."""
    versions_root = Path("versions")

    if docs_version:
        major, minor = parse_minor_version(docs_version)
        normalized = f"v{major}.{minor}"
        target = versions_root / normalized / DOC_REL_PATH
        if not target.exists():
            raise FileNotFoundError(
                f"Documentation file not found for version {normalized}: {target}"
            )
        return [target]

    min_tuple = parse_minor_version(min_docs_version)
    matched: list[tuple[tuple[int, int], Path]] = []

    for candidate in versions_root.glob(f"v*/{DOC_REL_PATH}"):
        version_dir = candidate.parts[1]
        try:
            ver_tuple = parse_minor_version(version_dir)
        except ValueError:
            continue
        if ver_tuple >= min_tuple:
            matched.append((ver_tuple, candidate))

    matched.sort(key=lambda item: item[0])
    if not matched:
        raise RuntimeError(
            f"No {DOC_REL_PATH} files found for versions >= {min_docs_version}."
        )
    return [path for _, path in matched]


def github_get(url: str, accept: str = "application/vnd.github+json") -> str:
    req = urllib.request.Request(url)
    req.add_header("Accept", accept)
    req.add_header("User-Agent", "rancher-product-docs-cli-sync")
    token = os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def resolve_release(target_tag: str, include_prereleases: bool) -> dict:
    if target_tag:
        return json.loads(github_get(f"{GITHUB_API}/tags/{target_tag}"))

    releases = json.loads(github_get(f"{GITHUB_API}?per_page=20"))
    for rel in releases:
        if rel.get("draft"):
            continue
        if not include_prereleases and rel.get("prerelease"):
            continue
        return rel

    raise RuntimeError(f"No matching releases found in {UPSTREAM_REPO}.")


def extract_current_tag(adoc_text: str) -> str:
    match = re.search(
        r"https://github\.com/rancher/rancher-cli/blob/([^/]+)/COMMANDS\.md",
        adoc_text,
    )
    return match.group(1) if match else ""


def slugify_anchor(heading: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", heading.strip().lower()).strip("_")
    return f"[#_{slug}]"


def normalize_heading_key(heading: str) -> str:
    """Normalize subsection headings for case- and punctuation-insensitive matching."""
    text = heading.strip().lower().replace("&", "and")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def is_prime_entry(cmd_cell: str, desc_cell: str) -> bool:
    clean_cmd = cmd_cell.strip("` ").lower()
    if any(clean_cmd.startswith(prefix) for prefix in PRIME_COMMAND_PREFIXES):
        return True
    return "rancher prime feature" in desc_cell.lower()


def clean_pandoc_adoc_artifacts(text: str, *, in_table: bool) -> str:
    """Normalize Pandoc AsciiDoc escapes back to literal +, \\| (in tables), and clean inline code."""

    def _clean_span(match: re.Match) -> str:
        return re.sub(r"\+\+([<>\[\]{}|\\^~*#_]+)\+\+", r"\1", match.group(0))

    cleaned = re.sub(r"`[^`]+`", _clean_span, text)
    cleaned = cleaned.replace("{plus}", "+")
    cleaned = cleaned.replace("{vbar}", r"\|" if in_table else "|")
    return cleaned


def extract_existing_admonitions(commands_section: str) -> dict[str, list[str]]:
    """Preserve existing AsciiDoc admonition blocks (delimited or paragraph) per subsection."""
    admonitions: dict[str, list[str]] = {}
    current_key = ""
    lines = commands_section.splitlines()
    i = 0
    admon_markers = {"[NOTE]", "[TIP]", "[IMPORTANT]", "[CAUTION]", "[WARNING]"}

    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("=== "):
            current_key = normalize_heading_key(stripped[4:])
            i += 1
            continue

        if stripped in admon_markers:
            has_leading_ifeval = (
                i > 0 and lines[i - 1].strip().startswith("ifeval::[")
            )
            block: list[str] = []
            if has_leading_ifeval:
                block.append(lines[i - 1].rstrip())
            block.append(lines[i].rstrip())

            if i + 1 < len(lines) and lines[i + 1].strip() == "====":
                block.append(lines[i + 1].rstrip())
                i += 2
                while i < len(lines):
                    block.append(lines[i].rstrip())
                    if lines[i].strip() == "====":
                        break
                    i += 1
            else:
                i += 1
                while i < len(lines):
                    nxt = lines[i].strip()
                    if not nxt or nxt.startswith(
                        ("===", "|===", "ifeval::", "endif::", "[")
                    ):
                        i -= 1
                        break
                    block.append(lines[i].rstrip())
                    i += 1

            if (
                has_leading_ifeval
                and i + 1 < len(lines)
                and lines[i + 1].strip() == "endif::[]"
            ):
                i += 1
                block.append(lines[i].rstrip())

            admonitions.setdefault(current_key, []).append("\n".join(block))

        i += 1

    return admonitions


def rewrite_relative_md_links(md_snippet: str, tag: str) -> str:
    """Resolve repo-relative Markdown links to release-pinned GitHub URLs before Pandoc runs."""

    def _repl(match: re.Match) -> str:
        label, target = match.group(1), match.group(2).strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            return match.group(0)
        clean_target = target.lstrip("./")
        return f"[{label}](https://github.com/{UPSTREAM_REPO}/blob/{tag}/{clean_target})"

    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _repl, md_snippet)


def run_pandoc_gfm_to_adoc(gfm_text: str) -> str:
    result = subprocess.run(
        ["pandoc", "--from", "gfm", "--to", "asciidoc", "--wrap=none"],
        input=gfm_text,
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout


def extract_subsection_gfm_elements(section_lines: list[str]) -> tuple[list[str], list[str]]:
    """Extract Markdown admonitions and the Markdown table from a subsection, ignoring prose."""
    admonitions_gfm: list[str] = []
    table_gfm: list[str] = []
    i = 0

    while i < len(section_lines):
        stripped = section_lines[i].strip()

        # Normalize bold-prefixed blockquotes (> **Note:** ...) into GFM alerts (> [!NOTE]) for Pandoc
        bold_alert = re.match(
            r"^>\s*\*{1,2}(Note|Tip|Important|Caution|Warning)\*{1,2}:?\s*(.*)$",
            stripped,
            re.IGNORECASE,
        )
        gfm_alert = re.match(
            r"^>\s*\[!(NOTE|TIP|IMPORTANT|CAUTION|WARNING)\]\s*(.*)$",
            stripped,
            re.IGNORECASE,
        )

        if gfm_alert or bold_alert:
            match = gfm_alert or bold_alert
            alert_type = match.group(1).upper()
            remainder = match.group(2).strip()
            block = [f"> [!{alert_type}]"]
            if remainder:
                block.append(f"> {remainder}")
            i += 1
            while i < len(section_lines) and section_lines[i].lstrip().startswith(">"):
                block.append(section_lines[i].rstrip())
                i += 1
            admonitions_gfm.append("\n".join(block))
            continue

        # Capture Markdown table lines
        if (
            stripped.startswith("|")
            and i + 1 < len(section_lines)
            and re.match(r"^\|[\s:-]+\|", section_lines[i + 1].strip())
        ):
            while i < len(section_lines) and section_lines[i].strip().startswith("|"):
                table_gfm.append(section_lines[i].strip())
                i += 1
            break

        i += 1

    return admonitions_gfm, table_gfm


def postprocess_pandoc_table(
    pandoc_table_adoc: str, is_prime_section: bool
) -> list[str]:
    """Parse Pandoc's AsciiDoc table rows and apply Rancher Docs formatting and Prime guards."""
    lines = pandoc_table_adoc.strip().splitlines()
    start_idx = next((idx for idx, l in enumerate(lines) if l.strip() == "|==="), None)
    end_idx = next(
        (idx for idx in range(len(lines) - 1, -1, -1) if lines[idx].strip() == "|==="),
        None,
    )
    if start_idx is None or end_idx is None or end_idx <= start_idx:
        return lines

    rows: list[tuple[str, str]] = []
    pending_cells: list[str] = []

    for raw_line in lines[start_idx + 1 : end_idx]:
        stripped = raw_line.strip()
        if not stripped or not stripped.startswith("|"):
            continue
        body = stripped[1:]
        if re.search(r"(?<!\\)\|", body):
            col1, col2 = re.split(r"(?<!\\)\|", body, maxsplit=1)
            rows.append((col1.strip(), col2.strip()))
            pending_cells.clear()
        else:
            pending_cells.append(body.strip())
            if len(pending_cells) == 2:
                rows.append((pending_cells[0], pending_cells[1]))
                pending_cells.clear()

    if not rows:
        return []

    hdr_col1, hdr_col2 = rows[0]
    out: list[str] = [
        '[cols="1,2",options="header"]',
        "|===",
        f"| {hdr_col1} | {hdr_col2}",
        "",
    ]

    for cmd_raw, desc_raw in rows[1:]:
        cmd_adoc = clean_pandoc_adoc_artifacts(cmd_raw, in_table=True)
        desc_adoc = clean_pandoc_adoc_artifacts(desc_raw, in_table=True)

        if desc_adoc and not re.search(r"[.!?]$", desc_adoc):
            desc_adoc += "."

        is_prime = is_prime_section or is_prime_entry(cmd_adoc, desc_adoc)
        wrap_row = not is_prime_section and is_prime

        if is_prime and desc_adoc:
            desc_adoc = re.sub(
                r"^\*\(?Rancher Prime Feature\)?:?\*:?\s*",
                "",
                desc_adoc,
                flags=re.IGNORECASE,
            )
            desc_adoc = f"*(Rancher Prime feature):* {desc_adoc}"

        if wrap_row:
            out.append('ifeval::["{build-type}" != "community"]')
        out.append(f"| {cmd_adoc}")
        out.append(f"| {desc_adoc}")
        if wrap_row:
            out.append("endif::[]")
        out.append("")

    out.append("|===")
    return out


def convert_commands_md_to_adoc(
    md_text: str, tag: str, existing_admonitions: dict[str, list[str]]
) -> str:
    out: list[str] = [
        "[#_commands]",
        "== Commands",
        "",
        (
            f"The following commands are available in {{rancher-product-name}} CLI as of "
            f"https://github.com/rancher/rancher-cli/blob/{tag}/COMMANDS.md[`release {tag}`]. "
            f"For the live catalog, which also lists the generated `get <kind>`, `patch <kind>` "
            f"and `delete <kind>` commands, run `rancher schema`; `rancher schema <command>` "
            f"shows one command in detail. Refer to the "
            f"https://github.com/rancher/rancher-cli/blob/{tag}/REFERENCE.md[CLI reference] "
            f"for further architectural details."
        ),
        "",
    ]

    if "" in existing_admonitions:
        for preserved in existing_admonitions[""]:
            out.append(preserved.strip())
            out.append("")

    lines = md_text.splitlines()
    i = 0

    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("# ") and not stripped.startswith("## "):
            i += 1
            continue

        heading_match = re.match(r"^#{2,3}\s+(.+)$", stripped)
        if not heading_match:
            i += 1
            continue

        heading = heading_match.group(1).strip()
        i += 1
        sec_lines: list[str] = []
        while i < len(lines) and not re.match(r"^\s*#{1,3}\s+", lines[i]):
            sec_lines.append(lines[i])
            i += 1

        admonitions_gfm, table_gfm = extract_subsection_gfm_elements(sec_lines)
        if not table_gfm:
            # Skip prose-only sections (such as conformance surface counts)
            continue

        is_prime_section = heading.lower() in PRIME_SECTIONS
        if is_prime_section:
            out.append('ifeval::["{build-type}" != "community"]')
        out.append(slugify_anchor(heading))
        out.append(f"=== {heading}")
        out.append("")

        norm_key = normalize_heading_key(heading)
        if admonitions_gfm:
            for admon_md in admonitions_gfm:
                prepared_md = rewrite_relative_md_links(admon_md, tag)
                admon_adoc = clean_pandoc_adoc_artifacts(
                    run_pandoc_gfm_to_adoc(prepared_md).strip(), in_table=False
                )
                out.append(admon_adoc)
                out.append("")
        elif norm_key in existing_admonitions:
            for preserved in existing_admonitions[norm_key]:
                out.append(preserved.strip())
                out.append("")

        prepared_table_md = rewrite_relative_md_links("\n".join(table_gfm), tag)
        raw_table_adoc = run_pandoc_gfm_to_adoc(prepared_table_md)
        out.extend(postprocess_pandoc_table(raw_table_adoc, is_prime_section))
        out.append("")

        if is_prime_section:
            out.append("endif::[]")
            out.append("")

    return "\n".join(out).rstrip() + "\n\n"


def update_adoc_file(path: Path, new_tag: str, commands_md: str) -> tuple[bool, str]:
    content = path.read_text(encoding="utf-8")
    old_tag = extract_current_tag(content)

    if old_tag == new_tag:
        return False, old_tag

    start_marker = "[#_commands]\n== Commands"
    end_marker = "[#_limitations]\n== Limitations"

    start_idx = content.find(start_marker)
    end_idx = content.find(end_marker)
    if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
        raise ValueError(f"Could not locate Commands section boundaries in {path}")

    existing_admonitions = extract_existing_admonitions(content[start_idx:end_idx])
    new_commands_block = convert_commands_md_to_adoc(
        commands_md, new_tag, existing_admonitions
    )

    updated = content[:start_idx] + new_commands_block + content[end_idx:]

    today = datetime.date.today().isoformat()
    updated = re.sub(
        r"^:revdate:\s*\d{4}-\d{2}-\d{2}", f":revdate: {today}", updated, flags=re.M
    )

    if updated == content:
        return False, old_tag

    path.write_text(updated, encoding="utf-8")
    return True, old_tag


def main() -> None:
    target_tag = os.environ.get("TARGET_TAG", "").strip()
    docs_version = os.environ.get("DOCS_VERSION", "").strip()
    min_docs_version = os.environ.get("MIN_DOCS_VERSION", "v2.16").strip()
    include_pre = os.environ.get("INCLUDE_PRERELEASES", "true").lower() == "true"

    doc_files = resolve_doc_files(docs_version, min_docs_version)
    release = resolve_release(target_tag, include_pre)
    new_tag = release["tag_name"]
    release_url = release["html_url"]

    raw_commands_url = (
        f"https://raw.githubusercontent.com/{UPSTREAM_REPO}/{new_tag}/COMMANDS.md"
    )
    commands_md = github_get(raw_commands_url, accept="text/plain")

    updated_paths: list[str] = []
    old_tag_reported = ""

    for path in doc_files:
        changed, old_tag = update_adoc_file(path, new_tag, commands_md)
        if old_tag and not old_tag_reported:
            old_tag_reported = old_tag
        if changed:
            updated_paths.append(path.as_posix())
            print(f"Updated {path}: {old_tag} -> {new_tag}")
        else:
            print(f"No update needed for {path} (already at {new_tag})")

    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as f:
            f.write(f"updated={'true' if updated_paths else 'false'}\n")
            f.write(f"new_tag={new_tag}\n")
            f.write(f"old_tag={old_tag_reported}\n")
            f.write(f"release_url={release_url}\n")
            f.write(f"updated_files={','.join(updated_paths)}\n")


if __name__ == "__main__":
    main()