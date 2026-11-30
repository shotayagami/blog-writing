#!/usr/bin/env python3
"""ブログ原稿の上限と下限を数える。使い方: bounds.py 原稿.md  /  bounds.py --selftest"""
import re, sys

LIMITS = {'para_min': 2, 'para_max': 4, 'tables_max': 3, 'chars_min': 4000, 'chars_max': 7000}


def blocks(text):
    text = re.sub(r'\A---\n.*?\n---\n', '', text, flags=re.S)       # フロントマター
    text = re.sub(r'^(`{3,}).*?^\1\s*$', '```', text, flags=re.S | re.M)  # コードブロックは印だけ残す
    text = re.sub(r'^:::.*?^:::\s*$', '', text, flags=re.S | re.M)     # Qiita の note
    return text, [b.strip() for b in re.split(r'\n\s*\n', text) if b.strip()]


def check(text):
    body, bs = blocks(text)
    body = body.replace('```', '')
    def is_para(b):
        first = b.splitlines()[0]
        # <img> などの HTML の行は、画像・図と同じく段落に数えない
        return not (first.startswith(('#', '|', '-', '*', '!', '>', '`')) or re.match(r'\d+\. |</?[A-Za-z]', first))
    out, tables, prev_heading = [], 0, False
    for i, b in enumerate(bs):
        if b.startswith('|'):
            tables += 1
        if not is_para(b):
            prev_heading = b.startswith('#')
            continue
        n = len([s for s in re.split(r'(?<=[。！？])', b) if s.strip()])
        # 見出しのすぐ後と、表・図・コード・箇条書きの直前の 1 文は、導入として許す
        lead = prev_heading or (i + 1 < len(bs) and not is_para(bs[i + 1]) and not bs[i + 1].startswith('#'))
        if n > LIMITS['para_max'] or (n < LIMITS['para_min'] and not lead):
            out.append(f'段落 {n} 文 ({LIMITS["para_min"]}〜{LIMITS["para_max"]}): {b[:30]}…')
        prev_heading = False
    if tables > LIMITS['tables_max']:
        out.append(f'表 {tables} 個 (上限 {LIMITS["tables_max"]})')
    chars = len(re.sub(r'\s|\]\([^)]*\)|</?[A-Za-z][^>]*>', '', body))  # リンクの URL と HTML のタグは数えない
    if not LIMITS['chars_min'] <= chars <= LIMITS['chars_max']:
        out.append(f'本文 {chars} 字 ({LIMITS["chars_min"]}〜{LIMITS["chars_max"]})')
    return out


def selftest():
    ok = '# 見出し\n\n導入の 1 文です。\n\n' + ('あ。' * 3 + '\n\n') * 2 + '次のとおりです。\n\n|a|\n|-|\n'
    assert not [m for m in check(ok) if m.startswith('段落')], check(ok)
    bad = '前。\n\n本文。\n\n' + 'い。' * 5 + '\n\n|a|\n|-|\n\n|b|\n|-|\n\n|c|\n|-|\n\n|d|\n|-|\n\n```\nう。\n```\n'
    got = check(bad)
    assert sum(m.startswith('段落') for m in got) == 3 and any(m.startswith('表 4') for m in got), got
    # HTML の画像の行は段落に数えず、前の 1 文は導入として許す。タグの中の URL や alt は字数に入れない
    img = '# 見出し\n\n' + 'あ。' * 2 + '\n\n次の画面です。\n\n<img src="https://example.com/a.png" alt="画面" width="320">\n\n' + 'い。' * 2 + '\n'
    assert not [m for m in check(img) if m.startswith('段落')], check(img)
    assert '本文 19 字' in ' '.join(check(img)), check(img)
    # 「<コード>」のような ASCII の英字で始まらない山括弧は、タグとして消さない
    assert '本文 10 字' in ' '.join(check('/c/<コード>\n\nう。\n')), check('/c/<コード>\n\nう。\n')
    print('selftest ok')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    else:
        res = check(open(sys.argv[1], encoding='utf-8').read())
        print('\n'.join(res) or '範囲内')
        sys.exit(1 if res else 0)
