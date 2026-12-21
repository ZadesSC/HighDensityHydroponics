"""Contract tests for release safety and the installable package."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import rimworld_build as build


class BuildContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        subprocess.run(['git', '-C', str(self.root), 'config', 'user.email', 'ci@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(self.root), 'config', 'user.name', 'CI test'], check=True)
        for name, data in {
            'About/About.xml': '<ModMetaData><name>Example</name><supportedVersions><li>1.7</li></supportedVersions></ModMetaData>',
            'LoadFolders.xml': '<loadFolders><v1.7><li>1.7</li></v1.7></loadFolders>',
            '1.7/Assemblies/Example.dll': 'fake DLL',
            'Source/Example.cs': '// source',
            '.github/placeholder': '',
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.root), 'commit', '-qm', 'fixture'], check=True)
        self.cfg = {'slug': 'Example', 'defaultBranch': 'main', 'supportedVersions': ['1.7'],
                    'include': ['About', 'LoadFolders.xml', '1.7'], 'assemblyMode': 'committed',
                    'assemblies': ['1.7/Assemblies/Example.dll'], 'sourceGlobs': ['Source/**/*.cs']}
        self.now = dt.datetime(2026, 10, 26)

    def test_calendar_versions_and_channels(self):
        for version, channel in [('v2026.10.26', 'stable'), ('v2026.10.26.1', 'stable'),
                                 ('v2026.10.26-beta.1', 'prerelease')]:
            self.assertEqual(build.validate_version(version, channel), version)
        for version, channel in [('v2026.02.30', 'stable'), ('v0.2.0', 'stable'),
                                 ('v2026.10.26-beta.1', 'stable'), ('v2026.10.26', 'prerelease'),
                                 ('v2026.10.26.0', 'stable'), ('v2026.10.26;echo x', 'stable')]:
            with self.assertRaises(ValueError):
                build.validate_version(version, channel)

    def test_semver_versions_and_channels(self):
        for version, channel in [('v2.0.1', 'stable'), ('v0.1.0', 'stable'), ('v10.20.30', 'stable'),
                                 ('v2.1.0-beta.1', 'prerelease'), ('v2.1.0-rc.2', 'prerelease')]:
            self.assertEqual(build.validate_version(version, channel, 'semver'), version)
        for version, channel in [('2.0.1', 'stable'), ('v2.0', 'stable'), ('v02.0.1', 'stable'),
                                 ('v2.0.1-beta.1', 'stable'), ('v2.0.1', 'prerelease'),
                                 ('v2.0.1-beta.0', 'prerelease'),
                                 ('v2.0.1;echo x', 'stable'), ('v1\u0662.0.0', 'stable')]:
            with self.assertRaises(ValueError):
                build.validate_version(version, channel, 'semver')
        with self.assertRaises(ValueError):
            build.validate_version('v2.0.1', 'stable')

    def test_semver_needs_an_explicit_version(self):
        self.cfg['versionScheme'] = 'semver'
        self.assertEqual(build.select_version(self.root, self.cfg, 'stable', 'v2.0.1', {}, self.now), 'v2.0.1')
        with self.assertRaisesRegex(ValueError, 'explicit version'):
            build.select_version(self.root, self.cfg, 'stable', '', {}, self.now)

    def test_semver_tag_release_uses_the_tag(self):
        self.cfg['versionScheme'] = 'semver'
        subprocess.run(['git', '-C', str(self.root), 'branch', '-M', 'main'], check=True)
        subprocess.run(['git', '-C', str(self.root), 'update-ref', 'refs/remotes/origin/main', 'HEAD'], check=True)
        subprocess.run(['git', '-C', str(self.root), 'tag', 'v2.0.1'], check=True)
        env = {'GITHUB_EVENT_NAME': 'push', 'GITHUB_REF_TYPE': 'tag', 'GITHUB_REF_NAME': 'v2.0.1'}
        self.assertEqual(build.select_version(self.root, self.cfg, 'stable', '', env, self.now), 'v2.0.1')

    def test_semver_release_must_match_mod_version(self):
        self.cfg['versionScheme'] = 'semver'
        about = self.root / 'About/About.xml'
        about.write_text('<ModMetaData><name>Example</name><supportedVersions><li>1.7</li>'
                         '</supportedVersions><modVersion>2.0.1</modVersion></ModMetaData>')
        self.assertEqual(build.package(self.root, self.cfg, 'v2.0.1', 'stable', {})['modVersion'], '2.0.1')
        build.package(self.root, self.cfg, 'v2.0.1-beta.1', 'prerelease', {})
        with self.assertRaisesRegex(ValueError, 'does not match'):
            build.package(self.root, self.cfg, 'v2.0.2', 'stable', {})
        about.write_text('<ModMetaData><name>Example</name><supportedVersions><li>1.7</li>'
                         '</supportedVersions></ModMetaData>')
        with self.assertRaisesRegex(ValueError, 'missing'):
            build.package(self.root, self.cfg, 'v2.0.1', 'stable', {})

    def test_unknown_version_scheme_is_rejected(self):
        (self.root / build.CONFIG).write_text(json.dumps({'schemaVersion': 1, 'slug': 'Example',
                                                         'assemblyMode': 'committed', 'versionScheme': 'calver'}))
        with self.assertRaisesRegex(ValueError, 'versionScheme'):
            build.config(self.root)

    def test_same_day_allocation_and_explicit_collision(self):
        for tag in ['v2026.10.26', 'v2026.10.26.1', 'v2026.10.26-beta.1']:
            subprocess.run(['git', '-C', str(self.root), 'tag', tag], check=True)
        self.assertEqual(build.select_version(self.root, self.cfg, 'stable', '', {}, self.now), 'v2026.10.26.2')
        self.assertEqual(build.select_version(self.root, self.cfg, 'prerelease', '', {}, self.now), 'v2026.10.26-beta.2')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            build.select_version(self.root, self.cfg, 'stable', 'v2026.10.26', {}, self.now)

    def test_stable_release_rejects_dev_branch(self):
        with self.assertRaisesRegex(ValueError, 'must run from'):
            build.select_version(self.root, self.cfg, 'stable', '',
                                 {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF_NAME': 'dev'}, self.now)

    def test_tag_release_requires_permitted_ancestry(self):
        with self.assertRaisesRegex(ValueError, 'outside'):
            build.select_version(self.root, self.cfg, 'stable', '',
                                 {'GITHUB_EVENT_NAME': 'push', 'GITHUB_REF_TYPE': 'tag',
                                  'GITHUB_REF_NAME': 'v2026.10.26'}, self.now)

    def test_source_change_invalidates_fingerprint(self):
        (self.root / '.github/assembly-fingerprints.json').write_text(build.dump(build.fingerprint(self.root, self.cfg)))
        build.check_fingerprint(self.root, self.cfg)
        (self.root / 'Source/Example.cs').write_text('// changed')
        with self.assertRaisesRegex(ValueError, 'Source or committed DLL changed'):
            build.check_fingerprint(self.root, self.cfg)

    def test_dll_change_invalidates_fingerprint(self):
        (self.root / '.github/assembly-fingerprints.json').write_text(build.dump(build.fingerprint(self.root, self.cfg)))
        (self.root / '1.7/Assemblies/Example.dll').write_text('changed DLL')
        with self.assertRaisesRegex(ValueError, 'Source or committed DLL changed'):
            build.check_fingerprint(self.root, self.cfg)

    def test_compile_cannot_silently_use_an_old_dll(self):
        self.cfg.update(assemblyMode='compile', commands=[['git', 'status', '--porcelain']])
        build.prepare(self.root, self.cfg)
        with self.assertRaisesRegex(ValueError, 'Missing or empty runtime'):
            build.collect_files(self.root, self.cfg)

    def test_download_version_does_not_leak_into_msbuild(self):
        self.cfg.update(assemblyMode='compile', commands=[['python3', '-c',
                        'import os; assert not any(k.lower() == "version" for k in os.environ)']])
        with patch.dict(os.environ, {'VERSION': 'dev.2026.10.26.1.1.gabcdef123456'}):
            build.prepare(self.root, self.cfg)

    def test_dependency_dll_cannot_be_redistributed(self):
        (self.root / '1.7/Assemblies/0Harmony.dll').write_text('dependency')
        with self.assertRaisesRegex(ValueError, 'Unexpected dependency'):
            build.collect_files(self.root, self.cfg)

    def test_load_folder_must_exist_in_package(self):
        (self.root / 'LoadFolders.xml').write_text('<loadFolders><v1.7><li>Missing</li></v1.7></loadFolders>')
        with self.assertRaisesRegex(ValueError, 'absent from ZIP'):
            build.collect_files(self.root, self.cfg)

    def test_supported_versions_must_match(self):
        self.cfg['supportedVersions'] = ['1.6']
        with self.assertRaisesRegex(ValueError, 'Supported versions differ'):
            build.collect_files(self.root, self.cfg)

    def test_symlinks_and_traversal_are_rejected(self):
        for name in ['../secret', '/etc/passwd', 'Source\\file']:
            with self.assertRaises(ValueError):
                build.safe_path(self.root, name)
        (self.root / '1.7/linked.xml').symlink_to(self.root / 'About/About.xml')
        with self.assertRaises(ValueError):
            build.collect_files(self.root, self.cfg)

    def test_reproducible_zip_and_build_identity(self):
        env = {'GITHUB_RUN_NUMBER': '42', 'GITHUB_RUN_ATTEMPT': '2'}
        version = build.select_version(self.root, self.cfg, 'dev', '', env, self.now)
        self.assertRegex(version, r'^dev\.2026\.10\.26\.42\.2\.g[0-9a-f]{12}$')
        first = build.package(self.root, self.cfg, version, 'dev', env)
        archive = self.root / 'dist' / first['package']
        original = archive.read_bytes()
        second = build.package(self.root, self.cfg, version, 'dev', env)
        self.assertEqual(original, archive.read_bytes())
        self.assertEqual(first['packageSha256'], second['packageSha256'])
        with zipfile.ZipFile(archive) as bundle:
            self.assertTrue(all(name.startswith('Example/') for name in bundle.namelist()))
            self.assertFalse(any(Path(name).name.upper() == 'BUILD_INFO.JSON' for name in bundle.namelist()))
        internal = json.loads((self.root / '.rimworld-ci/build-info.json').read_text())
        self.assertEqual(internal['commit'], build.git(self.root, 'rev-parse', 'HEAD'))
        self.assertEqual(internal['packageSha256'], first['packageSha256'])
        self.assertEqual({p.name for p in (self.root / 'dist').iterdir()}, {first['package'], 'SHA256SUMS'})
        sums = (self.root / 'dist/SHA256SUMS').read_text()
        self.assertIn(first['packageSha256'] + '  ' + first['package'], sums)
        self.assertEqual(len(sums.splitlines()), 1)

    def test_legacy_build_info_is_excluded_from_allowed_folders(self):
        (self.root / 'About/BUILD_INFO.json').write_text('{"old": true}')
        files, _ = build.collect_files(self.root, self.cfg)
        self.assertNotIn('About/BUILD_INFO.json', files)


    def add_frozen_16(self, commit=True):
        """A frozen 1.6 build next to the 1.7 one, as committed DLL plus About/LoadFolders entries."""
        files = {
            'About/About.xml': '<ModMetaData><name>Example</name>\n  <!-- kept -->\n  <supportedVersions>\n'
                               '    <li>1.6</li>\n    <li>1.7</li>\n  </supportedVersions>\n</ModMetaData>\n',
            'LoadFolders.xml': '<loadFolders>\n  <!-- 1.6 is frozen -->\n  <v1.6>\n    <li>1.6</li>\n  </v1.6>\n'
                               '  <v1.7>\n    <li>1.7</li>\n  </v1.7>\n</loadFolders>\n',
            '1.6/Assemblies/Example.dll': 'frozen 1.6 DLL',
        }
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        if commit:
            subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True)
            subprocess.run(['git', '-C', str(self.root), 'commit', '-qm', 'frozen 1.6'], check=True)
        return build.digest(self.root / '1.6/Assemblies/Example.dll')

    def test_prebuilt_dll_survives_compile_and_ships_unchanged(self):
        sha = self.add_frozen_16()
        self.cfg.update(assemblyMode='compile', commands=[['python3', '-c',
                        'from pathlib import Path; p = Path("1.7/Assemblies/Example.dll"); '
                        'p.parent.mkdir(parents=True, exist_ok=True); p.write_text("rebuilt")']],
                        supportedVersions=['1.6', '1.7'], include=['About', 'LoadFolders.xml', '1.6', '1.7'],
                        prebuiltAssemblies={'1.6/Assemblies/Example.dll': sha})
        build.prepare(self.root, self.cfg)
        files, _ = build.collect_files(self.root, self.cfg)
        self.assertEqual(files['1.6/Assemblies/Example.dll'], b'frozen 1.6 DLL')
        self.assertEqual(files['1.7/Assemblies/Example.dll'], b'rebuilt')
        info = build.package(self.root, self.cfg, build.select_version(self.root, self.cfg, 'dev', '', {}, self.now),
                             'dev', {})
        self.assertEqual(info['assemblySha256']['1.6/Assemblies/Example.dll'], sha)
        self.assertEqual(info['prebuiltAssemblies'], ['1.6/Assemblies/Example.dll'])
        self.assertIn('Prebuilt, SHA256-pinned: `1.6/Assemblies/Example.dll`',
                      (self.root / 'release-notes.txt').read_text())

    def test_prebuilt_dll_must_match_its_pin(self):
        self.add_frozen_16()
        self.cfg.update(supportedVersions=['1.6', '1.7'], include=['About', 'LoadFolders.xml', '1.6', '1.7'],
                        prebuiltAssemblies={'1.6/Assemblies/Example.dll': '0' * 64})
        with self.assertRaisesRegex(ValueError, 'build config pins'):
            build.collect_files(self.root, self.cfg)

    def test_prebuilt_dll_must_be_committed(self):
        sha = self.add_frozen_16(commit=False)
        self.cfg.update(supportedVersions=['1.6', '1.7'], include=['About', 'LoadFolders.xml', '1.6', '1.7'],
                        prebuiltAssemblies={'1.6/Assemblies/Example.dll': sha})
        with self.assertRaisesRegex(ValueError, 'not committed'):
            build.collect_files(self.root, self.cfg)

    def test_prebuilt_dll_must_exist_in_head_and_match_its_bytes(self):
        name = '1.6/Assemblies/Example.dll'
        sha = self.add_frozen_16(commit=False)
        self.cfg.update(supportedVersions=['1.6', '1.7'], include=['About', 'LoadFolders.xml', '1.6', '1.7'],
                        prebuiltAssemblies={name: sha})
        subprocess.run(['git', '-C', str(self.root), 'add', name], check=True)
        with self.assertRaisesRegex(ValueError, 'not committed'):
            build.collect_files(self.root, self.cfg)
        subprocess.run(['git', '-C', str(self.root), 'commit', '-qm', 'pin DLL'], check=True)
        (self.root / name).write_bytes(b'local replacement')
        self.cfg['prebuiltAssemblies'][name] = build.digest(self.root / name)
        with self.assertRaisesRegex(ValueError, 'differs from HEAD'):
            build.collect_files(self.root, self.cfg)

    def test_prebuilt_config_is_validated(self):
        base = {'schemaVersion': 1, 'slug': 'Example', 'assemblyMode': 'compile',
                'assemblies': ['1.7/Assemblies/Example.dll'], 'supportedVersions': ['1.7']}
        for extra, message in [
                ({'prebuiltAssemblies': {'1.7/Assemblies/Example.dll': 'a' * 64}}, 'both built'),
                ({'assemblies': ['./1.6/Assemblies/Example.dll'],
                  'prebuiltAssemblies': {'1.6/Assemblies/Example.dll': 'a' * 64}}, 'both built'),
                ({'prebuiltAssemblies': {'1.6/Assemblies/Example.dll': 'not-a-hash'}}, 'lowercase SHA256'),
                ({'omitVersions': ['1.7']}, 'overlap'),
                ({'omitVersions': ['1.6', '1.6']}, 'unique'),
                ({'omitVersions': ['latest']}, 'RimWorld versions')]:
            (self.root / build.CONFIG).write_text(json.dumps({**base, **extra}))
            with self.assertRaisesRegex(ValueError, message):
                build.config(self.root)

    def test_omitted_version_is_trimmed_from_the_package_only(self):
        self.add_frozen_16()
        self.cfg['omitVersions'] = ['1.6']
        files, about = build.collect_files(self.root, self.cfg)
        self.assertEqual([x.text for x in about.findall('supportedVersions/li')], ['1.7'])
        self.assertIn(b'<!-- kept -->', files['About/About.xml'])
        folders = files['LoadFolders.xml'].decode()
        self.assertNotIn('v1.6', folders)
        self.assertIn('<!-- 1.6 is frozen -->', folders)
        self.assertIn('<v1.7>', folders)
        self.assertFalse(any(name.startswith('1.6/') for name in files))
        self.assertIn('<li>1.6</li>', (self.root / 'About/About.xml').read_text())
        self.assertIn('<v1.6>', (self.root / 'LoadFolders.xml').read_text())

    def test_omitted_version_cannot_ship_even_as_prebuilt(self):
        sha = self.add_frozen_16()
        self.cfg.update(omitVersions=['1.6'], prebuiltAssemblies={'1.6/Assemblies/Example.dll': sha})
        self.cfg['include'].append('1.6')
        with self.assertRaisesRegex(ValueError, 'omitted version 1.6'):
            build.collect_files(self.root, self.cfg)

    def test_omitted_version_cannot_ship_nested_content(self):
        self.add_frozen_16()
        content = self.root / '1.6/Defs/Plants.xml'
        content.parent.mkdir()
        content.write_text('<Defs/>')
        self.cfg['omitVersions'] = ['1.6']
        self.cfg['include'].append('1.6/Defs')
        with self.assertRaisesRegex(ValueError, 'omitted version 1.6'):
            build.collect_files(self.root, self.cfg)

    def test_comment_does_not_count_as_an_omitted_version(self):
        path = self.root / 'About/About.xml'
        path.write_text(path.read_text().replace('<supportedVersions>',
                                                 '<supportedVersions><!-- <li>1.6</li> -->'))
        self.cfg['omitVersions'] = ['1.6']
        with self.assertRaisesRegex(ValueError, 'does not list'):
            build.collect_files(self.root, self.cfg)

    def test_omission_preserves_commented_examples_and_surrounding_bytes(self):
        self.add_frozen_16()
        self.cfg['omitVersions'] = ['1.6']
        about = (b'<ModMetaData><!-- <supportedVersions><li>1.6</li></supportedVersions> -->'
                 b'<supportedVersions><!-- <li>1.6</li> -->\r\n<li>1.7</li></supportedVersions></ModMetaData>')
        folders = b'<loadFolders><!-- <v1.6><li>1.6</li></v1.6> --><v1.7><li>1.7</li></v1.7></loadFolders>'
        (self.root / 'About/About.xml').write_bytes(about.replace(b'\r\n', b'\r\n<li>1.6</li>'))
        for mapping in (b'<v1.6 />', b'<v1.6><li/></v1.6 >', b'<v1.6><!-- </v1.6> --><li>1.6</li></v1.6>'):
            with self.subTest(mapping=mapping):
                (self.root / 'LoadFolders.xml').write_bytes(folders.replace(b'<v1.7>', mapping + b'<v1.7>'))
                files, _ = build.collect_files(self.root, self.cfg)
                self.assertEqual(files['About/About.xml'], about)
                self.assertEqual(files['LoadFolders.xml'], folders)

    def test_omitted_version_must_be_in_about(self):
        self.cfg['omitVersions'] = ['1.5']
        with self.assertRaisesRegex(ValueError, 'does not list'):
            build.collect_files(self.root, self.cfg)

    def test_new_about_version_still_fails_when_omitting(self):
        self.add_frozen_16()
        about = self.root / 'About/About.xml'
        about.write_text(about.read_text().replace('<li>1.7</li>', '<li>1.7</li>\n    <li>1.8</li>'))
        self.cfg['omitVersions'] = ['1.6']
        with self.assertRaisesRegex(ValueError, 'Supported versions differ'):
            build.collect_files(self.root, self.cfg)

if __name__ == '__main__':
    unittest.main()
