"""Verify the explicit clean source export, without reading ignored runtime files."""
from pathlib import Path
import argparse, csv, hashlib, re, subprocess, sys
ROOT = Path(__file__).resolve().parents[1]
MANIFEST = 'SOURCE_MANIFEST.csv'
SECRET_PATTERNS = {
    'absolute Windows account path': rb'(?i)C:[/\\]+Users[/\\]+(?!(?:x|example|fixture|user)(?:[/\\]|\b))[A-Za-z0-9._-]+[/\\]',
    'OpenAI-like key': rb'\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}',
    'GitHub token': rb'\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}',
    'Google key': rb'\bAIza[A-Za-z0-9_-]{30,}',
    'Slack token': rb'\bxox[baprs]-[A-Za-z0-9-]{15,}',
    'private key block': rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
}
TEXT = {'.py','.md','.html','.js','.qml','.sh','.json','.txt','.cmd','.csv','.gitignore','.gitattributes','LICENSE'}

def check(index=False):
    with (ROOT/MANIFEST).open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
    expected={r['Path']:r['SHA256'] for r in rows}
    if len(expected)!=len(rows) or MANIFEST in expected: raise SystemExit('Invalid or duplicate manifest paths')
    known=set(expected)|{MANIFEST}
    actual={p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_file() and '.git' not in p.relative_to(ROOT).parts}
    errors=[]
    for path in sorted(known-actual):errors.append('Missing: '+path)
    for path in sorted(actual-known):errors.append('Unexpected file (contents not read): '+path)
    for path,digest in sorted(expected.items()):
        p=ROOT/path
        if not p.is_file() or ROOT.resolve() not in p.resolve().parents:continue
        raw=p.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper()!=digest.upper():errors.append('SHA mismatch: '+path)
        if p.suffix.lower() in TEXT or p.name in TEXT:
            for label,pat in SECRET_PATTERNS.items():
                # Avoid printing any candidate secret or source snippets.
                if re.search(pat,raw):
                    # These two reviewed UI/audio tests intentionally exercise generic synthetic account paths.
                    # Do not exempt any other path or any non-fixture account name.
                    if label == 'absolute Windows account path' and path in ('tests/test_bubble.py','tests/test_ears.py'):
                        names=re.findall(rb'(?i)C:[/\\]+Users[/\\]+([A-Za-z0-9._-]+)[/\\]',raw)
                        if names and all(n.lower() in {b'x',b'example',b'fixture',b'user',b'test',b'tester',b'alice',b'bob',b'owner',b'me',b'someone',b'sample'} for n in names):continue
                    errors.append(f'Review required: {path} ({label})')
    if index:
        tracked=set(subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split('\0'))-{''}
        if tracked!=known:errors.append('Git index inventory differs from manifest allowlist')
        for path,digest in expected.items():
            if path in tracked and hashlib.sha256(subprocess.check_output(['git','show',':'+path],cwd=ROOT)).hexdigest().upper()!=digest.upper():errors.append('Git byte normalization changed: '+path)
    if errors:
        print('\n'.join(errors));return 1
    print(f'PASS: {len(expected)} exact source/assets and one manifest; no unexpected files; pattern scan clean'+('; index bytes exact' if index else ''))
    return 0
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--index',action='store_true');sys.exit(check(parser.parse_args().index))
