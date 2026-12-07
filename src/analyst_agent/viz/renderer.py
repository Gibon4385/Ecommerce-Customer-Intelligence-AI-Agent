"""Render a self-contained chart directly from query rows and a presentation choice."""

import json
import re
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from analyst_agent.db.base import QueryResult

THEMES = {
    "default": ("#19595b", "#f5faf9"),
    "executive": ("#283f78", "#edf1fa"),
    "minimal": ("#353535", "#ffffff"),
}
CHARTS = ("bar", "line")

_SCRIPT = """
const {rows,columns,kind,orientation} = JSON.parse(document.querySelector('#data').textContent);
const picker = document.querySelector('select'), svg = document.querySelector('svg');
function mark(tag,attrs) {
  const el=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [key,value] of Object.entries(attrs)) el.setAttribute(key,value);
  svg.append(el); return el;
}
function draw(){
  svg.replaceChildren();
  const i=Number(picker.value), values=rows.map(r=>r[i]);
  const nums=values.filter(v=>typeof v==='number');
  const lo=Math.min(0,...nums), hi=Math.max(0,...nums), span=hi-lo||1;
  const horizontal=orientation==='h', points=[];
  const scale=v=>horizontal ? 65+550*(v-lo)/span : 250-210*(v-lo)/span;
  const center=n=>(n+.5)*(horizontal?210:550)/rows.length+(horizontal?40:65);
  const width=.7*(horizontal?210:550)/rows.length;
  rows.forEach((r,n)=>{
    if(typeof r[i]!=='number'){points.push(null);return;}
    const v=scale(r[i]), c=center(n), z=scale(0);
    const [x,y]=horizontal?[v,c]:[c,v];
    const el=kind==='line'?mark('circle',{cx:x,cy:y,r:4}):mark('rect',
      horizontal?{x:Math.min(z,v),y:c-width/2,width:Math.abs(z-v),height:width}:
      {x:c-width/2,y:Math.min(z,v),width,height:Math.abs(z-v)});
    const tip=document.createElementNS(svg.namespaceURI,'title');
    tip.textContent=r[0]+' · '+columns[i]+' = '+r[i]; el.append(tip);
    if(kind==='line' && points.at(-1)){
      const [a,b]=points.at(-1);mark('line',{x1:a,y1:b,x2:x,y2:y,stroke:'currentColor'});
    }
    points.push([x,y]);
    if(n===0 || n===rows.length-1 || rows.length<=6){
      mark('text',{x:horizontal?4:c,y:horizontal?c:272,'text-anchor':horizontal?'start':'middle'})
        .textContent=r[0];
    }
  });
}
picker.onchange=draw; draw();
"""


def render(
    question: str,
    summary: str,
    result: QueryResult,
    path: Path,
    theme: str,
    kind: str,
    orientation: str,
    layout: str,
) -> None:
    if kind not in CHARTS or orientation not in ("v", "h") or theme not in THEMES:
        raise ValueError("不支援的圖表或版型")
    if path.suffix.lower() != ".html":
        raise ValueError("報表路徑須以 .html 結尾")
    color, background = THEMES[theme]
    columns = result.columns
    rows = result.rows
    options = "".join(
        f'<option value="{i}">{escape(c)}</option>'
        for i, c in enumerate(columns)
        if i and any(isinstance(row[i], (int, float)) for row in rows)
    )
    payload = json.dumps(
        dict(rows=rows, columns=columns, kind=kind, orientation=orientation),
        default=str,
        ensure_ascii=False,
        allow_nan=False,
    ).replace("<", "\\u003c")
    headings = "".join(f"<th>{escape(c)}</th>" for c in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in rows
    )
    chart = (
        (
            f'<label>指標 <select>{options}</select></label><svg viewBox="0 0 680 300" '
            f'role="img" aria-label="{escape(question)}"></svg><script type="application/json" '
            f'id="data">{payload}</script><script>{_SCRIPT}</script>'
        )
        if options
        else ""
    )
    slots = {
        "<heading/>": f"<h1>{escape(question)}</h1>",
        "<insight/>": f"<p>{escape(summary)}</p>",
        "<chart/>": chart,
        "<rows/>": (
            f"<details open><summary>查詢明細</summary><table><thead><tr>{headings}</tr>"
            f"</thead><tbody>{body}</tbody></table></details>"
        ),
    }
    # The provider controls placement only. All content and scripts come from the renderer.
    allowed = r"(?:</?(?:main|header|section)>|<(?:heading|insight|chart|rows)/>|\s)+"
    if not re.fullmatch(allowed, layout) or any(layout.count(slot) != 1 for slot in slots):
        raise ValueError("HTML 版面須包含標題、摘要、圖表與明細各一次")
    content = re.sub(r"<\w+/>", lambda match: slots[match[0]], layout)
    html = f"""<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(question)}</title>
<style>body{{font:16px system-ui;max-width:960px;margin:3rem auto;padding:1rem;color:{color};
background:{background}}}svg{{display:block;width:100%;fill:currentColor}}svg text{{font:11px
 system-ui}}th,td{{text-align:left;padding:.4rem;border-bottom:1px solid #ccc}}</style>
{content}</html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        tmp.write(html)
    Path(tmp.name).replace(path)
