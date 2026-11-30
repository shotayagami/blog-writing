#!/usr/bin/env python3
"""原稿を Qiita に限定共有で投稿・更新する。
使い方: qiita.py 原稿.md          送る内容と今の記事との差分を表示するだけで、何も送らない
        qiita.py 原稿.md --send   画像を R2 に上げてから、Qiita に投稿 (id が無いとき) か更新 (id があるとき) をする
        qiita.py --selftest
原稿の先頭は Qiita CLI と同じ形のフロントマター (title, tags, private, updated_at, id, organization_url_name)。
- 新規の投稿は必ず private: true で送る。公開への切り替えは利用者が Qiita の画面で行う。
- 更新では公開範囲を変えない (今の記事の private をそのまま送る)。
- 更新の前に、今の記事の updated_at がフロントマターの値と同じかを確かめ、違えば止める (画面で直した記事を上書きしないため)。
- 新規の投稿の前に、同じタイトルの記事が自分の最近の記事に無いかを確かめる (二重投稿を防ぐため)。
- 原稿の本文は書き換えない。画像の参照は送る本文の中だけで R2 の URL に置き換え、原稿には id と updated_at の行だけを書き戻す。
トークンは ~/.env.claude-work (BLOG_WRITING_ENV_FILE で変えられる) の QIITA_TOKEN の行だけを読み、表示しない。
"""
import datetime, difflib, json, os, re, sys, urllib.error, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2_upload  # noqa: E402

try:
    import yaml
except ImportError:
    sys.exit('PyYAML がありません (pip install pyyaml)')

API = 'https://qiita.com/api/v2'
FM_RE = re.compile(r'\A---\r?\n(.*?\r?\n)---\r?\n', re.S)


def split(text):
    m = FM_RE.match(text)
    if not m:
        sys.exit('原稿の先頭にフロントマター (--- で囲んだ title, tags など) がありません')
    meta = yaml.safe_load(m[1]) or {}
    if not meta.get('title'):
        sys.exit('フロントマターに title がありません')
    if not isinstance(meta.get('tags'), list) or not meta['tags']:
        sys.exit('フロントマターの tags は 1 つ以上のタグを並べたリストにしてください')
    if isinstance(meta.get('updated_at'), datetime.datetime):  # 引用符なしで書くと YAML が日時として読む
        meta['updated_at'] = meta['updated_at'].isoformat()
    return meta, text[m.end():].lstrip('\r\n')


def write_back(text, fields):
    """フロントマターの該当行だけを書き換える。行が無ければ末尾に足す。ほかの行と本文、改行コードはそのまま。"""
    m = FM_RE.match(text)
    assert m, 'split() で確かめ済み'
    nl = '\r\n' if m[0].endswith('\r\n') else '\n'
    fm = m[1]
    for k, v in fields.items():
        line = f'{k}: {json.dumps(v, ensure_ascii=False)}{nl}'
        fm, n = re.subn(rf'^{k}:.*\r?\n', lambda _: line, fm, count=1, flags=re.M)
        if not n:
            fm += line
    return f'---{nl}{fm}---{nl}' + text[m.end():]


def token():
    if r2_upload.ENV_FILE.is_file():
        for line in r2_upload.ENV_FILE.read_text(encoding='utf-8').splitlines():
            k, sep, v = line.partition('=')
            if sep and k.strip() == 'QIITA_TOKEN' and v.strip():
                return v.strip().strip('"\'')
    sys.exit(f'{r2_upload.ENV_FILE} に QIITA_TOKEN がありません')


def call(method, path, tok, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'})
    hint = ('\n投稿は届いている可能性があります。https://qiita.com/drafts と自分の記事一覧で同じタイトルの記事を確かめ、'
            'あればその id と updated_at を原稿に書いてから送り直してください') if method == 'POST' else ''
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors='replace')[:500]
        sys.exit(f'Qiita API {method} {path} が失敗しました (HTTP {e.code}): {msg}' + (hint if e.code >= 500 else ''))
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f'Qiita API {method} {path} が失敗しました ({e})' + hint)


def payload(meta, body, remote):
    p = {'title': meta['title'], 'body': body, 'tags': [{'name': str(t), 'versions': []} for t in meta['tags']],
         'private': remote['private'] if remote else True}
    if meta.get('organization_url_name'):
        p['organization_url_name'] = meta['organization_url_name']
    return p


def conflict(meta, remote):
    """更新してよければ None、止めるなら理由を返す。"""
    if remote and remote['updated_at'] != meta.get('updated_at'):
        return (f'Qiita の記事は {remote["updated_at"]} に更新されていて、原稿の updated_at '
                f'({meta.get("updated_at")!r}) と違います。画面での編集を原稿に取り込み、updated_at を合わせてから送ってください')
    return None


def remote_as_article(remote):
    """Qiita の記事を、原稿と同じ形 (フロントマター + 本文) の文字列にする。"""
    fm = {'title': remote['title'], 'tags': [t['name'] for t in remote['tags']], 'private': remote['private'],
          'updated_at': remote['updated_at'], 'id': remote['id']}
    return '---\n' + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False) + '---\n' + remote['body']


def show(p, remote, uploads):
    print(('更新' if remote else '新規投稿 (限定共有)') + f': {p["title"]}')
    print('タグ: ' + ', '.join(t['name'] for t in p['tags']) + f' / private: {p["private"]}')
    if remote:
        if remote['title'] != p['title']:
            print(f'タイトルが変わります: {remote["title"]} -> {p["title"]}')
        old = [t['name'] for t in remote['tags']]
        if [t.lower() for t in old] != [t['name'].lower() for t in p['tags']]:  # Qiita はタグ名を既存の表記に正規化する
            print('タグが変わります: ' + ', '.join(old) + ' -> ' + ', '.join(t['name'] for t in p['tags']))
    for line in uploads:
        print(line)
    if remote:
        diff = difflib.unified_diff(remote['body'].splitlines(), p['body'].splitlines(), 'Qiita', '送る本文', lineterm='', n=1)
        print('\n'.join(diff) or '本文の差分はありません')


def main():
    args = sys.argv[1:]
    if args == ['--selftest']:
        return selftest()
    send = '--send' in args
    files = [a for a in args if a != '--send']
    if len(files) != 1:
        sys.exit(__doc__)
    path = Path(files[0])
    raw = path.read_bytes()
    text = raw.decode('utf-8')
    meta, body = split(text)
    if not meta.get('id') and meta.get('private') is False:
        sys.exit('新規の投稿は限定共有で送ります。フロントマターを private: true にしてください')
    tok = token() if (meta.get('id') or send) else None
    remote = call('GET', f'/items/{meta["id"]}', tok) if meta.get('id') else None
    if remote and meta.get('private') is not None and meta['private'] != remote['private']:
        print(f'注意: 原稿の private ({meta["private"]}) と Qiita の記事 ({remote["private"]}) が違います。公開範囲は変えずに送ります')
    reason = conflict(meta, remote)
    if reason:
        remote_copy = path.with_name(path.stem + '.remote.md')
        remote_copy.write_text(remote_as_article(remote), encoding='utf-8')
        sys.exit(f'{reason}\nQiita のタイトル・タグ・本文を {remote_copy} に保存しました')

    images = r2_upload.plan(path)
    env = r2_upload.load_env(required=send) if images else None
    mapping, uploads, todo = {}, [], []
    for ref, f, key in images:
        if env is None:  # 表示だけで R2 の資格情報が無いとき
            uploads.append(f'画像 上げる    {ref} -> <R2_PUBLIC_BASE_URL>/{key} (R2 の資格情報が無いので未確認)')
            continue
        url = r2_upload.public_url(env, key)
        mapping[ref] = url
        if r2_upload.exists(url):
            uploads.append(f'画像 上げ済み  {ref}')
        else:
            uploads.append(f'画像 上げる    {ref} -> {url}')
            todo.append((f, key))
    p = payload(meta, r2_upload.rewrite(body, mapping), remote)
    show(p, remote, uploads)
    if not send:
        print('\n(表示だけです。送るときは --send を付けてください)')
        return

    if not remote:
        mine = call('GET', '/authenticated_user/items?page=1&per_page=20', tok)
        same = [i for i in mine if i['title'] == p['title']]
        if same:
            sys.exit(f'同じタイトルの記事がすでにあります: {same[0]["url"]}\n'
                     'この原稿の記事なら、その id と updated_at をフロントマターに書いてから送り直してください')
    for f, key in todo:
        r2_upload.put(env, f, key)
    res = call('PATCH', f'/items/{meta["id"]}', tok, p) if remote else call('POST', '/items', tok, p)
    done = f'{"更新しました" if remote else "投稿しました"}: {res["url"]}'
    if path.read_bytes() != raw:  # 送っている間に原稿が書き換わったら、上書きせずに値だけ知らせる
        sys.exit(f'{done}\n原稿が途中で変わったので書き戻していません。フロントマターに id: "{res["id"]}" と '
                 f'updated_at: "{res["updated_at"]}" を書いてください')
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(write_back(text, {'id': res['id'], 'updated_at': res['updated_at']}).encode('utf-8'))
    os.replace(tmp, path)
    print(done)


def selftest():
    text = '---\ntitle: T\ntags:\n  - A\nprivate: true\nupdated_at: \'\'\nid: null\n---\n\n本文 ![x](images/x.png)\n'
    meta, body = split(text)
    assert meta['tags'] == ['A'] and meta['id'] is None and body.startswith('本文')
    out = write_back(text, {'id': 'abc', 'updated_at': '2026-11-29T10:00:00+09:00', 'slide': False})
    assert split(out)[0] == dict(meta, id='abc', updated_at='2026-11-29T10:00:00+09:00', slide=False), out
    assert out.endswith(body) and '  - A\n' in out
    crlf = text.replace('\n', '\r\n')
    out = write_back(crlf, {'id': 'abc'})
    assert out.count('\r\n') == crlf.count('\r\n') + 0 and '\nid' not in out.replace('\r\nid', ''), repr(out)
    assert split(out)[0]['id'] == 'abc'
    # 引用符なしの updated_at は YAML が日時として読むので、文字列に戻して比べる
    m3, _ = split(text.replace("updated_at: ''", 'updated_at: 2026-11-29T10:00:00+09:00'))
    assert conflict(m3, {'updated_at': '2026-11-29T10:00:00+09:00'}) is None, m3
    p = payload(meta, body, None)
    assert p['private'] is True and p['tags'] == [{'name': 'A', 'versions': []}]
    assert payload(meta, body, {'private': False})['private'] is False  # 更新では公開範囲を変えない
    m2 = dict(meta, updated_at='2026-11-29T10:00:00+09:00')
    assert conflict(m2, {'updated_at': '2026-11-29T10:00:00+09:00'}) is None
    assert conflict(m2, {'updated_at': '2026-11-29T11:00:00+09:00'})
    assert conflict(meta, None) is None
    r = {'title': 'T2', 'tags': [{'name': 'B'}], 'private': True, 'updated_at': 'u', 'id': 'i', 'body': '本文\n'}
    assert split(remote_as_article(r)) == ({'title': 'T2', 'tags': ['B'], 'private': True, 'updated_at': 'u', 'id': 'i'}, '本文\n')
    try:
        split('---\ntitle: T\ntags: Python\n---\n')
        raise AssertionError('tags が文字列でも通った')
    except SystemExit:
        pass
    print('selftest ok')


if __name__ == '__main__':
    main()
