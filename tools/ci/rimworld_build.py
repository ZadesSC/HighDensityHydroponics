#!/usr/bin/env python3
"""Shared RimWorld package contract; standard library only, no game installation."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zipfile
from zoneinfo import ZoneInfo

CONFIG = '.github/rimworld-build.json'
EXCLUDED = {'bin', 'obj', '__pycache__', '.git', 'Source', 'Souce', 'packages'}
DATE_VERSION = r'v\d{4}\.\d{2}\.\d{2}(?:\.[1-9]\d*)?'
SEMVER_VERSION = r'v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)'
PRERELEASE = r'(?:-(alpha|beta|rc)\.[1-9]\d*)?'
RELEASE_VERSIONS = {'date': re.compile(DATE_VERSION + PRERELEASE, re.ASCII),
                    'semver': re.compile(SEMVER_VERSION + PRERELEASE, re.ASCII)}


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(value):
    return json.dumps(value, sort_keys=True, indent=2) + '\n'


def safe_path(root, name):
    relative = PurePosixPath(name)
    if not name or relative.is_absolute() or '..' in relative.parts or '\\' in name:
        raise ValueError(f'Unsafe relative path: {name}')
    path = root / name
    if path.is_symlink() or root.resolve() not in path.resolve().parents:
        raise ValueError(f'Path escapes package root or is a symlink: {name}')
    return path


def config(root):
    value = json.loads((root / CONFIG).read_text())
    if value['schemaVersion'] != 1 or not re.fullmatch(r'[A-Za-z][A-Za-z0-9]*', value['slug']):
        raise ValueError('Invalid schema version or mod slug')
    if value['assemblyMode'] not in ('compile', 'committed'):
        raise ValueError('assemblyMode must be compile or committed')
    if value.setdefault('versionScheme', 'date') not in RELEASE_VERSIONS:
        raise ValueError('versionScheme must be date or semver')
    prebuilt = value.setdefault('prebuiltAssemblies', {})
    if not isinstance(prebuilt, dict) or not all(
            isinstance(name, str) and isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{64}', sha, re.ASCII)
            for name, sha in prebuilt.items()):
        raise ValueError('prebuiltAssemblies must map each DLL path to its lowercase SHA256')
    if prebuilt:
        pinned = [safe_path(root, name).resolve() for name in prebuilt]
        for name in value.get('assemblies', []):
            output = safe_path(root, name).resolve()
            if output in pinned or (output.exists() and any(p.exists() and output.samefile(p) for p in pinned)):
                raise ValueError('A DLL cannot be both built (assemblies) and prebuilt (prebuiltAssemblies)')
    omitted = value.setdefault('omitVersions', [])
    if not isinstance(omitted, list) or not all(isinstance(v, str) and re.fullmatch(r'\d+\.\d+', v, re.ASCII)
                                                for v in omitted):
        raise ValueError('omitVersions must list RimWorld versions such as "1.6"')
    if len(set(omitted)) != len(omitted) or set(omitted) & set(value.get('supportedVersions', [])):
        raise ValueError('omitVersions must be unique and must not overlap supportedVersions')
    return value


def source_hashes(root, cfg):
    files = set()
    for pattern in cfg.get('sourceGlobs', []):
        files.update(p for p in root.glob(pattern) if p.is_file()
                     and not {'bin', 'obj', 'packages', '__pycache__'} & set(p.relative_to(root).parts))
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(files)}


def fingerprint(root, cfg):
    return {'schemaVersion': 1, 'sources': source_hashes(root, cfg),
            'assemblies': {name: digest(safe_path(root, name)) for name in cfg['assemblies']},
            'provenance': 'Committed source/assembly baseline; not proof of compilation. '
                          'Refresh only after rebuilding and validating the assemblies.'}


def check_fingerprint(root, cfg):
    saved = json.loads((root / '.github/assembly-fingerprints.json').read_text())
    current = fingerprint(root, cfg)
    if saved['sources'] != current['sources'] or saved['assemblies'] != current['assemblies']:
        raise ValueError('Source or committed DLL changed. Rebuild/validate, then refresh '
                         '.github/assembly-fingerprints.json; do not blindly accept new hashes.')


def validate_version(version, channel, scheme='date'):
    match = RELEASE_VERSIONS[scheme].fullmatch(version)
    if not match:
        if scheme == 'semver':
            raise ValueError('Use vMAJOR.MINOR.PATCH or vMAJOR.MINOR.PATCH-alpha.N/-beta.N/-rc.N')
        raise ValueError('Use vYYYY.MM.DD[.N] or vYYYY.MM.DD[.N]-alpha.N/-beta.N/-rc.N')
    if scheme == 'date':
        dt.datetime.strptime(version[1:11], '%Y.%m.%d')
    if bool(match.group(1)) != (channel == 'prerelease'):
        raise ValueError('Version suffix does not match the selected release channel')
    return version


def select_version(root, cfg, channel, requested, env=None, now=None):
    env = os.environ if env is None else env
    now = now or dt.datetime.now(ZoneInfo('America/Los_Angeles'))
    commit = git(root, 'rev-parse', 'HEAD')
    if channel == 'dev':
        return (f'dev.{now:%Y.%m.%d}.{env.get("GITHUB_RUN_NUMBER", "0")}.'
                f'{env.get("GITHUB_RUN_ATTEMPT", "1")}.g{commit[:12]}')
    event = env.get('GITHUB_EVENT_NAME', 'local')
    is_tag = event == 'push' and env.get('GITHUB_REF_TYPE') == 'tag'
    if event != 'local' and not is_tag:
        allowed = [cfg['defaultBranch']] + (['dev'] if channel == 'prerelease' else [])
        if env.get('GITHUB_REF_NAME') not in allowed:
            raise ValueError(f'{channel} releases must run from {allowed}')
    # A tag must point to a commit on the appropriate release branch.
    branch = 'dev' if channel == 'prerelease' and env.get('GITHUB_REF_NAME') == 'dev' else cfg['defaultBranch']
    if is_tag and channel == 'prerelease':
        candidates = [cfg['defaultBranch'], 'dev']
    else:
        candidates = [branch]
    if event != 'local':
        if not any(subprocess.run(['git', '-C', str(root), 'merge-base', '--is-ancestor',
                                   commit, 'origin/' + b], capture_output=True).returncode == 0
                   for b in candidates):
            raise ValueError('Release commit is outside the permitted release branches')
    tags = set(git(root, 'tag', '--list').splitlines())
    if is_tag:
        requested = env['GITHUB_REF_NAME']
    requested = requested.strip()
    if requested:
        version = validate_version(requested, channel, cfg.get('versionScheme', 'date'))
        if version in tags:
            if not is_tag:
                raise ValueError(f'Tag already exists: {version}')
            if git(root, 'rev-parse', f'{version}^{{commit}}') != commit:
                raise ValueError('Release tag does not match the packaged commit')
        return version
    if cfg.get('versionScheme', 'date') == 'semver':
        raise ValueError('SemVer releases need an explicit version, such as v1.2.3')
    prefix = now.strftime('v%Y.%m.%d')
    if channel == 'prerelease':
        number = 1
        while f'{prefix}-beta.{number}' in tags:
            number += 1
        return f'{prefix}-beta.{number}'
    version, number = prefix, 0
    while version in tags:
        number += 1
        version = f'{prefix}.{number}'
    return version


def fetch_references(root, cfg, temp):
    """Download compile-time reference packages, never redistribute their DLLs."""
    for item in cfg.get('references', []):
        package, version = item['package'].lower(), item['version'].lower()
        url = f'https://api.nuget.org/v3-flatcontainer/{package}/{version}/{package}.{version}.nupkg'
        archive_path = temp / (package + '.nupkg')
        with urllib.request.urlopen(url, timeout=90) as response:
            archive_path.write_bytes(response.read())
        destination = temp / item['destination']
        destination.mkdir(parents=True, exist_ok=True)
        count = 0
        with zipfile.ZipFile(archive_path) as archive:
            for name in archive.namelist():
                if name.startswith(item['prefix']) and name.endswith('.dll'):
                    (destination / PurePosixPath(name).name).write_bytes(archive.read(name))
                    count += 1
        if not count:
            raise ValueError(f'No reference assemblies in {url}: {item["prefix"]}')


def prepare(root, cfg):
    if cfg['assemblyMode'] == 'committed':
        check_fingerprint(root, cfg)
    else:
        if not cfg.get('commands'):
            raise ValueError('Compile mode requires a build command')
        for name in cfg['assemblies']:
            safe_path(root, name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix='rimworld-ci-') as directory:
        temp = Path(directory)
        fetch_references(root, cfg, temp)
        # MSBuild imports environment variables as properties, case-insensitively.
        # A download label such as dev.YYYY.MM.DD is not a NuGet/assembly Version.
        command_env = {key: value for key, value in os.environ.items() if key.lower() != 'version'}
        for command in cfg.get('commands', []):
            command = [part.replace('{references}', str(temp)) for part in command]
            print('+', ' '.join(command), flush=True)
            subprocess.run(command, cwd=root, check=True, env=command_env)


def packaged_assemblies(cfg):
    return [*cfg['assemblies'], *cfg.get('prebuiltAssemblies', {})]


def check_prebuilt(root, cfg, files):
    """A prebuilt DLL ships as committed: it must be tracked by git and match its pinned SHA256."""
    for name, expected in cfg.get('prebuiltAssemblies', {}).items():
        committed = subprocess.run(['git', '-C', str(root), 'cat-file', 'blob', f'HEAD:{name}'],
                                   capture_output=True)
        if committed.returncode != 0:
            raise ValueError(f'Prebuilt DLL is not committed to git: {name}')
        if committed.stdout != files[name]:
            raise ValueError(f'Prebuilt DLL differs from HEAD: {name}')
        actual = hashlib.sha256(files[name]).hexdigest()
        if actual != expected:
            raise ValueError(f'Prebuilt DLL {name} has SHA256 {actual}, but the build config pins {expected}. '
                             'Update the pin only after validating the new DLL.')


def remove_version_elements(data, omitted, *, about):
    """Use Expat's byte offsets to splice out real elements without reserializing the XML."""
    parser = expat.ParserCreate(encoding='UTF-8')
    stack = []
    spans = []
    counts = dict.fromkeys(omitted, 0)

    def start(tag, attrs):
        stack.append((tag, parser.CurrentByteIndex, []))

    def characters(text):
        stack[-1][2].append(text)

    def end(tag):
        _, begin, chunks = stack.pop()
        if about:
            if len(stack) != 2 or stack[-1][0] != 'supportedVersions' or tag != 'li':
                return
            version = ''.join(chunks).strip()
        else:
            if len(stack) != 1 or not tag.startswith('v'):
                return
            version = tag[1:]
        if version not in counts:
            return
        counts[version] += 1
        # For an empty element Expat already points past '/>', otherwise at '</'.
        finish = parser.CurrentByteIndex
        if data.startswith(b'</' + tag.encode(), finish):
            finish = data.index(b'>', finish) + 1
        spans.append((begin, finish))

    parser.StartElementHandler = start
    parser.CharacterDataHandler = characters
    parser.EndElementHandler = end
    parser.Parse(data, True)
    if about:
        for version, count in counts.items():
            if count != 1:
                raise ValueError(f'omitVersions names {version}, which About.xml does not list exactly once')
    for begin, finish in reversed(spans):
        data = data[:begin] + data[finish:]
    return data


def omit_versions(files, omitted):
    if not omitted:
        return
    for name in files:
        folder, sep, _ = name.partition('/')
        if sep and folder in omitted:
            raise ValueError(f'Cannot package files for omitted version {folder}: {name}')
    files['About/About.xml'] = remove_version_elements(files['About/About.xml'], omitted, about=True)
    if 'LoadFolders.xml' in files:
        files['LoadFolders.xml'] = remove_version_elements(files['LoadFolders.xml'], omitted, about=False)


def collect_files(root, cfg):
    paths = set()
    for name in cfg['include']:
        path = safe_path(root, name)
        if not path.exists():
            raise ValueError(f'Missing required package input: {name}')
        paths.update(path.rglob('*') if path.is_dir() else [path])
    files = {}
    for path in sorted(paths):
        relative = path.relative_to(root).as_posix()
        if (EXCLUDED & set(PurePosixPath(relative).parts)
                or path.suffix.lower() in ('.pdb', '.mdb') or relative.endswith('.deps.json')
                or path.name.upper() == 'BUILD_INFO.JSON'):
            continue
        safe_path(root, relative)
        if path.is_file():
            if path.suffix.lower() == '.xml':
                ET.parse(path)
            if path.suffix.lower() == '.dll' and relative not in packaged_assemblies(cfg):
                raise ValueError(f'Unexpected dependency or unlisted DLL: {relative}')
            files[relative] = path.read_bytes()
    required = ['About/About.xml', *packaged_assemblies(cfg)]
    for name in required:
        if name not in files or not files[name]:
            raise ValueError(f'Missing or empty runtime file: {name}')
    check_prebuilt(root, cfg, files)
    omit_versions(files, cfg.get('omitVersions', []))
    about = ET.fromstring(files['About/About.xml'])
    supported = [x.text for x in about.findall('supportedVersions/li')]
    if supported != cfg['supportedVersions']:
        raise ValueError('Supported versions differ between About.xml and build config')
    if 'LoadFolders.xml' in files:
        mappings = ET.fromstring(files['LoadFolders.xml'])
        if [node.tag for node in mappings] != ['v' + version for version in supported]:
            raise ValueError('LoadFolders.xml must explicitly map exactly the supported versions')
        for mapping in mappings:
            for node in mapping.findall('li'):
                folder = node.text
                if folder == '/':
                    continue
                safe_path(root, folder or '')
                if not any(name.startswith(folder.rstrip('/') + '/') for name in files):
                    raise ValueError(f'Load folder is absent from ZIP: {folder}')
    return files, about


def check_mod_version(about, version):
    """SemVer releases must match About.xml; a prerelease may also carry only its core version."""
    declared = (about.findtext('modVersion') or '').strip()
    allowed = {version[1:], version[1:].split('-')[0]}
    if declared not in allowed:
        raise ValueError(f'About.xml modVersion {declared or "(missing)"} does not match release {version}')


def package(root, cfg, version, channel, env=None):
    env = os.environ if env is None else env
    scheme = cfg.get('versionScheme', 'date')
    if channel != 'dev':
        validate_version(version, channel, scheme)
    elif not re.fullmatch(r'dev\.\d{4}\.\d{2}\.\d{2}\.\d+\.\d+\.g[0-9a-f]{12}', version):
        raise ValueError('Invalid development build identity')
    files, about = collect_files(root, cfg)
    if channel != 'dev' and scheme == 'semver':
        check_mod_version(about, version)
    commit = git(root, 'rev-parse', 'HEAD')
    pr = {}
    event_file = env.get('GITHUB_EVENT_PATH')
    if event_file and Path(event_file).is_file():
        pr = json.loads(Path(event_file).read_text()).get('pull_request', {})
    info = {'schemaVersion': 1, 'mod': cfg['slug'], 'version': version,
            'channel': channel, 'commit': commit, 'ref': env.get('GITHUB_REF', git(root, 'branch', '--show-current')),
            'event': env.get('GITHUB_EVENT_NAME', 'local'), 'supportedVersions': cfg['supportedVersions'],
            'omittedVersions': cfg.get('omitVersions', []),
            'modVersion': about.findtext('modVersion'), 'assemblyMode': cfg['assemblyMode'],
            'assemblyProvenance': ('Compiled from source in this run' if cfg['assemblyMode'] == 'compile'
                                   else 'Committed DLLs checked against source/assembly fingerprint baseline'),
            'dependencies': cfg.get('references', []) + cfg.get('dependencyNotes', []),
            'assemblySha256': {name: hashlib.sha256(files[name]).hexdigest() for name in packaged_assemblies(cfg)},
            'prebuiltAssemblies': sorted(cfg.get('prebuiltAssemblies', {})),
            'toolingCommit': env.get('RIMWORLD_TOOLING_REF', 'local'),
            'prNumber': pr.get('number'), 'prHeadCommit': pr.get('head', {}).get('sha'),
            'runId': env.get('GITHUB_RUN_ID'), 'runAttempt': env.get('GITHUB_RUN_ATTEMPT')}
    if env.get('GITHUB_RUN_ID'):
        info['runUrl'] = (f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}'
                          f'/actions/runs/{env["GITHUB_RUN_ID"]}')
    output = root / 'dist'
    # Only our generated dist directory is cleared, after any legacy validation/build steps.
    if output.is_symlink():
        raise ValueError('dist must not be a symlink')
    if output.exists():
        shutil.rmtree(output)
    output.mkdir()
    archive_path = output / f'{cfg["slug"]}-{version}.zip'
    with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(f'{cfg["slug"]}/{name}', date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    with zipfile.ZipFile(archive_path) as archive:
        if archive.testzip() or set(archive.namelist()) != {cfg['slug'] + '/' + name for name in files}:
            raise ValueError('ZIP verification failed')
        for name, data in files.items():
            if archive.read(cfg['slug'] + '/' + name) != data:
                raise ValueError(f'ZIP entry verification failed: {name}')
    info.update(package=archive_path.name, packageSha256=digest(archive_path), fileCount=len(files))
    # Build details are for the Actions summary, never a distribution asset.
    internal = root / '.rimworld-ci'
    internal.mkdir(exist_ok=True)
    (internal / 'build-info.json').write_text(dump(info))
    (output / 'SHA256SUMS').write_text(f'{digest(archive_path)}  {archive_path.name}\n')
    notes = [f'RimWorld: {", ".join(cfg["supportedVersions"])}.',
             f'Install: extract `{archive_path.name}` into your RimWorld Mods directory.',
             'Replace the existing mod folder before installing; keep only one copy enabled.',
             f'Commit: `{commit}`. Assembly mode: `{cfg["assemblyMode"]}`.'
             + (' Prebuilt, SHA256-pinned: ' + ', '.join(f'`{name}`' for name in cfg['prebuiltAssemblies']) + '.'
                if cfg.get('prebuiltAssemblies') else ''),
             'Required mods: ' + ', '.join(x.findtext('displayName') or x.findtext('packageId') or ''
                                           for x in about.findall('modDependencies/li')) + '.',
             'Download the named mod ZIP; GitHub source archives are not the installable package.']
    (root / 'release-notes.txt').write_text('\n\n'.join(notes) + '\n')
    print(f'Verified {archive_path.name}: {len(files)} files, SHA256 {info["packageSha256"]}')
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['select-version', 'build', 'fingerprint'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--channel', choices=['dev', 'stable', 'prerelease'], default='dev')
    parser.add_argument('--version', default='')
    args = parser.parse_args()
    root = args.root.resolve()
    cfg = config(root)
    if args.operation == 'fingerprint':
        (root / '.github/assembly-fingerprints.json').write_text(dump(fingerprint(root, cfg)))
        return
    if args.operation == 'select-version':
        version = select_version(root, cfg, args.channel, args.version)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
                output.write(f'version={version}\nartifact={cfg["slug"]}-{version}\n')
                output.write(f'slug={cfg["slug"]}\n')
                output.write(f'needs-dotnet={str(cfg.get("needsDotnet", False)).lower()}\n')
        print(version)
        return
    prepare(root, cfg)
    version = args.version or select_version(root, cfg, args.channel, '')
    package(root, cfg, version, args.channel)


if __name__ == '__main__':
    main()
