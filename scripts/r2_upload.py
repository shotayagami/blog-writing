#!/usr/bin/env python3
"""原稿が参照するローカル画像を R2 に上げ、公開 URL との対応を出す。
使い方: r2_upload.py 原稿.md [--send]  /  r2_upload.py --selftest
--send が無いときは、上げる予定のファイルと URL を表示するだけで何も送らない。
キーは <原稿名>/<内容の sha256 先頭 12 桁>-<ファイル名>。Qiita は画像を imgix 経由で 1 年キャッシュするので、
画像を直したら別のキーになるようにしている。資格情報は ~/.env.claude-work (BLOG_WRITING_ENV_FILE で変えられる) の R2_* の行だけを読み、表示しない。
コードブロックとインラインコードの中は画像として扱わない。
"""
import datetime, hashlib, hmac, mimetypes, os, re, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path

# 資格情報のファイル。環境変数 BLOG_WRITING_ENV_FILE で場所を変えられる
ENV_FILE = Path(os.environ.get('BLOG_WRITING_ENV_FILE') or Path.home() / '.env.claude-work')
KEYS = ('R2_ACCOUNT_ID', 'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY', 'R2_BUCKET', 'R2_PUBLIC_BASE_URL')
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.avif'}
IMAGE_RE = re.compile(r'!\[([^\]]*)\]\((?!https?://)([^)\s]+)(\s+"[^"]*")?\)')
# この書き方のローカル画像は書き換えられないので、送る前に止める
UNSUPPORTED_RE = re.compile(r'<img\b[^>]*\bsrc=["\'](?!https?://)|!\[[^\]]*\]\(<|!\[[^\]]*\]\[[^\]]*\]', re.I)
CODE_RE = re.compile(r'^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$|(`+)[^\n]*?\2', re.S | re.M)


def outside_code(text, fn):
    """コードの外の部分にだけ fn を当てる。"""
    out, pos = [], 0
    for m in CODE_RE.finditer(text):
        out += [fn(text[pos:m.start()]), m[0]]
        pos = m.end()
    return ''.join(out + [fn(text[pos:])])


def load_env(required=True):
    env = {}
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding='utf-8').splitlines():
            k, sep, v = line.partition('=')
            if sep and k.strip() in KEYS:
                env[k.strip()] = v.strip().strip('"\'')
    missing = [k for k in KEYS if not env.get(k)]
    if missing and required:
        sys.exit(f'{ENV_FILE} に {", ".join(missing)} がありません')
    return None if missing else env


def _hmac(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign(method, host, path, headers, payload_hash, access_key, secret, now, region='auto', service='s3'):
    """SigV4 の Authorization ヘッダーを返す。headers は署名に含めるもの (小文字のキー)。"""
    amz_date, day = now.strftime('%Y%m%dT%H%M%SZ'), now.strftime('%Y%m%d')
    hs = dict(headers, host=host, **{'x-amz-date': amz_date})
    names = sorted(hs)
    creq = '\n'.join([method, path, '', *(f'{n}:{hs[n].strip()}' for n in names), '', ';'.join(names), payload_hash])
    scope = f'{day}/{region}/{service}/aws4_request'
    sts = '\n'.join(['AWS4-HMAC-SHA256', amz_date, scope, hashlib.sha256(creq.encode()).hexdigest()])
    k = _hmac(_hmac(_hmac(_hmac(('AWS4' + secret).encode(), day), region), service), 'aws4_request')
    sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
    return f'AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={";".join(names)}, Signature={sig}', amz_date


def plan(article):
    """[(ローカルの参照, ファイル, キー)]。同じ参照は 1 回だけ数える。"""
    article = Path(article)
    base = article.parent.resolve()
    refs, bad = [], []
    def collect(seg):
        refs.extend(m[2] for m in IMAGE_RE.finditer(seg))
        bad.extend(m[0] for m in UNSUPPORTED_RE.finditer(seg))
        return seg
    outside_code(article.read_text(encoding='utf-8'), collect)
    if bad:
        sys.exit(f'書き換えられない画像の書き方があります (![説明](相対パス) で書いてください): {bad[0]}')
    out, seen = [], set()
    for ref in refs:
        if ref in seen:
            continue
        seen.add(ref)
        f = (base / urllib.parse.unquote(ref)).resolve()
        if not f.is_relative_to(base) or f.suffix.lower() not in IMAGE_EXT:
            sys.exit(f'原稿のフォルダの中にある画像ファイルだけを上げます: {ref}')
        if not f.is_file():
            sys.exit(f'画像がありません: {ref}')
        digest = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
        out.append((ref, f, f'{article.stem}/{digest}-{f.name}'))
    return out


def public_url(env, key):
    return env['R2_PUBLIC_BASE_URL'].rstrip('/') + '/' + urllib.parse.quote(key)


def put(env, f, key):
    data = f.read_bytes()
    host = f'{env["R2_ACCOUNT_ID"]}.r2.cloudflarestorage.com'
    path = '/' + urllib.parse.quote(f'{env["R2_BUCKET"]}/{key}')
    payload_hash = hashlib.sha256(data).hexdigest()
    headers = {'content-type': mimetypes.guess_type(f.name)[0] or 'application/octet-stream',
               'x-amz-content-sha256': payload_hash}
    auth, amz_date = sign('PUT', host, path, headers, payload_hash, env['R2_ACCESS_KEY_ID'],
                          env['R2_SECRET_ACCESS_KEY'], datetime.datetime.now(datetime.timezone.utc))
    req = urllib.request.Request(f'https://{host}{path}', data=data, method='PUT',
                                 headers=dict(headers, Authorization=auth, **{'x-amz-date': amz_date}))
    try:
        with urllib.request.urlopen(req, timeout=60):
            pass
    except urllib.error.HTTPError as e:
        sys.exit(f'画像のアップロードに失敗しました (HTTP {e.code}): {f.name}\n{e.read().decode(errors="replace")[:300]}')
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f'画像のアップロードに失敗しました ({e}): {f.name}')


def exists(url):
    # Cloudflare は既定の User-Agent (Python-urllib) を 403 で止める (2026-11-29 に R2 のカスタムドメインで実測)
    req = urllib.request.Request(url, method='HEAD', headers={'User-Agent': 'blog-writing-r2-upload'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        sys.exit(f'画像の公開 URL を確かめられません (HTTP {e.code}): {url}')
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f'画像の公開 URL を確かめられません ({e}): {url}')


def rewrite(text, mapping):
    """本文のローカル画像の参照を公開 URL に置き換える。mapping は {ローカルの参照: URL}。コードの中は変えない。"""
    sub = lambda m: f'![{m[1]}]({mapping.get(m[2], m[2])}{m[3] or ""})'
    return outside_code(text, lambda seg: IMAGE_RE.sub(sub, seg))


def selftest():
    # botocore tests/unit/auth/aws4_testsuite/get-vanilla (資格情報は test_sigv4.py の SECRET_KEY / ACCESS_KEY)
    now = datetime.datetime(2015, 8, 30, 12, 36, tzinfo=datetime.timezone.utc)
    auth, _ = sign('GET', 'example.amazonaws.com', '/', {}, hashlib.sha256(b'').hexdigest(), 'AKIDEXAMPLE',
                   'wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY', now, region='us-east-1', service='service')
    assert auth == ('AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, '
                    'SignedHeaders=host;x-amz-date, '
                    'Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31'), auth
    m = {'images/x.png': 'https://img.example/k'}
    text = ('![a](images/x.png) ![b](https://e.example/y.png) ![t](images/x.png "題")\n'
            '`![c](images/x.png)`\n```md\n![d](images/x.png)\n```\n')
    assert rewrite(text, m) == ('![a](https://img.example/k) ![b](https://e.example/y.png) '
                                '![t](https://img.example/k "題")\n`![c](images/x.png)`\n```md\n![d](images/x.png)\n```\n'), rewrite(text, m)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        art = Path(d, 'a.md')
        Path(d, 'x.png').write_bytes(b'png')
        art.write_text('![a](x.png) `![b](missing.png)`\n~~~\n![c](missing.png)\n~~~\n', encoding='utf-8')
        assert [r for r, _, _ in plan(art)] == ['x.png']
        for body in ('![a](../x.png)', '![a](a.md)', '<img src="x.png">', '![a][ref]'):
            art.write_text(body, encoding='utf-8')
            try:
                plan(art)
                raise AssertionError(body)
            except SystemExit:
                pass
    print('selftest ok')


def main():
    args = sys.argv[1:]
    if args == ['--selftest']:
        return selftest()
    send = '--send' in args
    files = [a for a in args if a != '--send']
    if len(files) != 1:
        sys.exit(__doc__)
    env = load_env()
    for ref, f, key in plan(files[0]):
        url = public_url(env, key)
        if exists(url):
            print(f'上げ済み  {ref} -> {url}')
        elif send:
            put(env, f, key)
            print(f'上げた    {ref} -> {url}')
        else:
            print(f'上げる予定 {ref} -> {url}')


if __name__ == '__main__':
    main()
