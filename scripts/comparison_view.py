"""A private, self-contained reader. The browser receives only the two AI drafts."""
from collections import defaultdict
from html import escape

from quietclerk.transcript import stamp
from meeting_comparison import IMPORTANT


STYLE = '''
:root{color-scheme:light;--ink:#202420;--sub:#59625b;--pen:#244ead;--line:#dcded8;--paper:#faf9f5;--warn:#88500f}
*{box-sizing:border-box}body{margin:0;color:var(--ink);background:var(--paper);font:16px/1.65 -apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo',sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1460px;width:92%;margin:42px auto 12vh}header,nav,.tools,footer{display:flex;gap:12px;align-items:center;flex-wrap:wrap}header{justify-content:space-between}h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,2.3vw,36px);letter-spacing:-.035em}h2{font-size:19px}h3{font-size:17px}small,.meta,footer{font-size:14px;color:var(--sub)}header b{font-size:15px;color:var(--pen)}nav{margin-top:22px;border-bottom:1px solid var(--line);gap:6px;position:sticky;top:0;z-index:2;background:var(--paper);padding-top:6px}
button,select{font:inherit;color:inherit;border:1px solid #b9beb6;border-radius:8px;background:white;padding:7px 14px;cursor:pointer;min-height:42px}nav button{background:none;border:none;border-radius:0;border-bottom:3px solid transparent}nav button[aria-pressed=true]{color:var(--pen);font-weight:750;border-color:var(--pen)}button:hover,summary:hover{color:var(--pen)}:focus-visible{outline:3px solid #325cce;outline-offset:3px}summary{cursor:pointer;font-weight:650;min-height:36px;padding-block:4px}summary::marker{color:var(--sub)}.tools{margin:20px 0}.tools span{margin-right:auto}.notice{border-left:3px solid #c49b54;padding:2px 16px;margin:18px 0;color:var(--warn)}.warning{color:var(--warn);font-size:14px}details.info{margin-bottom:18px;font-size:15px}.info p{max-width:78ch;color:var(--sub);padding:4px 0}.paper{background:white;border:1px solid var(--line);border-radius:12px;overflow:hidden}.pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.col{padding:20px clamp(18px,2.1vw,34px)}.col+.col{border-left:1px solid var(--line)}.band{padding:9px 24px;background:#f1f2ee;font-size:15px;border-block:1px solid var(--line);font-variant-numeric:tabular-nums;display:flex;align-items:center;gap:12px;flex-wrap:wrap}.band:first-child{border-top:0}.band select{margin-left:auto;font-size:14px;min-height:36px;padding:4px 9px}.point{padding:14px 0;border-bottom:1px solid #eceee9}.point:last-child{border:0}.point p{margin:4px 0;font-size:17px;max-width:68ch}.point b{color:var(--pen);font-size:14px}.point time{font-variant-numeric:tabular-nums;color:var(--sub);font-size:14px;margin-left:12px}.col details{margin-top:14px}.col summary{font-size:15px;color:var(--sub)}.col .prior{padding:10px 14px;background:#f6f7f3;border-radius:6px;font-size:15px}.empty{margin-top:10px;color:var(--sub)}footer{margin-top:26px}.results{margin-left:auto}button:disabled{cursor:default;color:var(--sub)}.check{margin-bottom:18px}.check li{padding:6px 0}.check a{color:var(--pen)}.band{scroll-margin-top:100px}a:focus{outline-offset:3px}::selection{background:#cfddfe}
@media(max-width:900px){main{margin-top:22px}.pair{grid-template-columns:1fr}.col+.col{border-left:0;border-top:1px dashed var(--line)}nav{flex-wrap:nowrap;overflow:auto}nav button{white-space:nowrap;min-height:46px;padding:7px 10px}.tools button,select{min-height:44px}.band{padding:10px 14px}.point p{font-size:16px}.tools span{width:100%}.results{margin-left:0}}
@media print{nav,.tools,footer,select{display:none}main{width:100%}.point{break-inside:avoid}}
'''

JS = '''
const pages = [...document.querySelectorAll('article')], tabs = [...document.querySelectorAll('nav button')];
tabs.forEach((tab,i)=>tab.onclick=()=>{
  pages.forEach((page,n)=>{page.hidden=n!==i;tabs[n].setAttribute('aria-pressed',String(n===i))});
  window.scrollTo(0,0);
});
for(const page of pages){
 const btn=page.querySelector('.expand');
 btn.onclick=()=>{const open=btn.getAttribute('aria-expanded')!=='true';page.querySelectorAll('details.rest').forEach(d=>d.open=open);btn.setAttribute('aria-expanded',String(open));btn.textContent=open?'논의 접기':'모든 논의 펼치기'};
}
const votes=[...document.querySelectorAll('select')],statusText=document.querySelector('#status'),save=document.querySelector('#save');
function chosen(){return votes.filter(v=>v.value).map(v=>v.id+','+v.value)}
for(const v of votes)v.onchange=()=>{save.disabled=!chosen().length;statusText.textContent=`${chosen().length}개 구간 판단`};
save.onclick=()=>{const file=URL.createObjectURL(new Blob(['구간,선택\\n'+chosen().join('\\n')],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=file;a.download='quietclerk-review.csv';a.click();setTimeout(()=>URL.revokeObjectURL(file),2000)};
'''


def point_html(item, links):
    times = ' · '.join(map(stamp, item['times'])) or '시각 없음'
    reasons = ' / '.join(item['flags'])
    note = f'<div class="warning">{escape(reasons)}</div>' if reasons else ''
    history = ''
    for match in links:
        label = '변경 여부 대조' if match['change'] else '관련 후보'
        history += (f'<details class="prior"><summary>{label} · {escape(match["date"])} · {escape(match["kind"])}</summary>'
                    f'{escape(match["text"])}</details>')
    return (f'<div class="point"><b>{escape(item["kind"])}</b><time>{times}</time>'
            f'<p>{escape(item["text"])}</p>{note}{history}</div>')


def column(label, items, history):
    main, rest = [], []
    for item in items:
        major = item['kind'] in IMPORTANT or item['flags'] or item.get('source') in history
        (main if major else rest).append(point_html(item, history.get(item.get('source'), ())))
    if not items:
        main.append('<p class="empty">이 구간에 연결된 항목이 없습니다.</p>')
    if not main and rest:
        main.append(rest.pop(0))
    if rest:
        main.append(f'<details class="rest"><summary>논의 등 {len(rest)}건</summary>{"".join(rest)}</details>')
    return f'<div class="col"><h3>{label} <small>· {len(items)}건</small></h3>{"".join(main)}</div>'


def page(i, data):
    m = data['counts']
    history = defaultdict(list)
    for item in data['links']:
        history[item['source']].append(item)
    sections = defaultdict(lambda: [[], []])
    for col, side in enumerate(('old', 'new')):
        for item in data[side]:
            sections[item['times'][0] // 600 if item['times'] else -1][col].append(item)
    rows = []
    for k in sorted(sections, key=lambda n: (n < 0, n)):
        a,b = sections[k]
        title = '근거 시각 없음' if k < 0 else f'{stamp(k*600)}부터'
        options = ''.join(f'<option>{v}</option>' for v in ['기존이 나음','새 초안이 나음','비슷함','둘 다 아쉬움','판단 보류'])
        rows.append(f'<div class="band" id="m{i}s{k}"><h2>{title}</h2>'
                    f'<select id="M{i}-S{k}" aria-label="{title} 초안 평가"><option value="">이 구간 평가</option>{options}</select></div>'
                    '<div class="pair">'+column('기존 초안',a,{})+column('새 초안',b,history)+'</div>')
    watch = [f'{stamp(at)} · 두 받아쓰기 결과가 달라요' for at in data['attention']]
    sent = ', '.join(m['external_text_to']) or '없음'
    alert = ''
    if watch:
        alert = (f'<details class="notice" open><summary>원음에서 확인할 곳 · {len(watch)}건</summary>'
                 f'<div>{"　/　".join(map(escape,watch))}</div></details>')
    return f'''<article {"hidden" if i>1 else ""}>
    <div class="tools"><span>새 요약 엔진　<b>{escape(m['engine'])}</b> · 외부로 글자를 보낸 엔진　{escape(sent)}</span>
    <small>저장된 구간 대조 {m['checks']}건 · 과거 회의 후보 {m['history']}건</small>
    <button class="expand" aria-expanded="false">모든 논의 펼치기</button></div>{alert}
    <details class="info"><summary>어떻게 비교했나요?</summary>
    <p>왼쪽은 저장된 요약이고 오른쪽은 같은 발언 구간에 저장된 교정과 직접 고친 내용을 적용한 새 요약입니다. 원음은 다시 처리하지 않습니다.</p>
    <p>첫 근거 시각으로 10분씩 묶었습니다. 한쪽이 비어 있어도 바로 누락이라고 볼 수는 없습니다.</p>
    <p>경고는 오답 판정이 아닙니다. 과거 회의는 요약이 끝난 뒤 이 Mac에서만 대조합니다. 미체크는 실제 미완료를 뜻하지 않습니다.</p></details>
    <div class="paper">{''.join(rows)}</div></article>'''


def render(meetings):
    tabs = ''.join(f'<button aria-pressed="{str(i==1).lower()}">{i}번 · {d["counts"]["minutes"]}분</button>'
                   for i,d in enumerate(meetings,1))
    pages = ''.join(page(i,d) for i,d in enumerate(meetings,1))
    return f'''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<title>QuietClerk · 회의록 비교</title><style>{STYLE}</style><main><header><h1>회의록 비교</h1><b>QuietClerk · 비공개</b></header>
<p class="meta">둘 다 AI가 작성한 초안입니다. 중요한 판단은 표시된 시각의 원음을 듣고 확인하세요.</p>
<nav aria-label="회의 선택">{tabs}</nav>{pages}
<footer>선택은 새로고침하면 사라집니다. 파일에는 구간 번호와 평가만 담깁니다.<span class="results" id="status" role="status"></span><button disabled id="save">평가 저장</button></footer></main><script>{JS}</script></html>'''
