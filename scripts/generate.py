import argparse
import html
from validate import ROOT, load, validate

def md(s):
    return s.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]").replace("<", "&lt;").replace(">", "&gt;")

def ordered(entries, config):
    return sorted(entries, key=lambda e:(config["categories"].index(e["category"]),e["name"].casefold(),e["id"]))

def render(entries, config):
    validate(entries, config)
    lines = ["# " + config["title"], "", config["purpose"], "",
             "Draft infrastructure. Only reviewed, approved entries may appear here.", ""]
    for category in config["categories"]:
        group = [e for e in ordered(entries,config) if e["category"] == category]
        if group:
            lines += ["## "+category, ""]
            lines += ["- ["+md(e["name"])+"](<"+e["url"]+">) - "+md(e["description"]) for e in group]
            lines.append("")
    if not entries:
        lines += ["No approved entries yet. This is not a launch-ready directory.", ""]
    lines += ["## Contributing", "", "See [contribution guidelines](contributing.md), [inclusion criteria](docs/inclusion-criteria.md) and [maintenance](docs/maintenance.md).", "", "[Static catalog preview](docs/catalog.html).", ""]
    return "\n".join(lines)

def render_html(entries, config):
    validate(entries, config)
    esc = lambda s: html.escape(s, quote=True)
    items = []
    for e in ordered(entries, config):
        items.append('<article><h2><a href="'+esc(e["url"])+'">'+esc(e["name"])+'</a></h2><p>'+esc(e["category"])+'</p><p>'+esc(e["description"])+'</p><p>Verified '+esc(e["verified_on"])+'</p><dl>'+''.join('<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>' for k,v in sorted(e["metadata"].items()))+'</dl><ul>'+''.join('<li><a href="'+esc(u)+'">Evidence '+str(i+1)+'</a></li>' for i,u in enumerate(e["sources"]))+'</ul></article>')
    return '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex"><title>'+esc(config["title"])+'</title><style>body{max-width:72rem;margin:auto;padding:1rem;font:1rem/1.6 system-ui}article{border-bottom:1px solid #888;padding:1rem 0;overflow-wrap:anywhere}input{max-width:100%;font:inherit}a:focus,input:focus{outline:3px solid currentColor}</style></head><body><main><h1>'+esc(config["title"])+'</h1><p>Draft preview. Not approved for publication.</p><label for="search">Filter catalog</label> <input id="search" type="search" aria-controls="catalog" disabled><noscript><p>Filtering requires JavaScript. All approved entries remain available below.</p></noscript><p id="count" aria-live="polite">'+str(len(entries))+(' entry' if len(entries)==1 else ' entries')+'</p><p id="empty"'+(' hidden' if entries else '')+'>No approved entries yet.</p><section id="catalog">'+''.join(items)+'</section></main><script>const input=document.getElementById("search");const cards=Array.from(document.querySelectorAll("#catalog article"),e=>[e,e.textContent.toLowerCase()]);const count=document.getElementById("count");const empty=document.getElementById("empty");input.disabled=cards.length===0;input.addEventListener("input",()=>{let n=0;const query=input.value.trim().toLowerCase();for(const [e,text] of cards){const hidden=!text.includes(query);if(e.hidden!==hidden)e.hidden=hidden;if(!hidden)n++}count.textContent=n+(n===1?" entry":" entries");empty.hidden=n!==0;empty.textContent=cards.length?"No matching entries.":"No approved entries yet."})</script></body></html>\n'

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    entries,config=load("entries.json"),load("config.json")
    for name,expected in (("README.md",render(entries,config)),("docs/catalog.html",render_html(entries,config))):
        path=ROOT/name
        if args.check:
            if path.read_text(encoding="utf-8")!=expected:
                raise SystemExit(name+" is stale")
        else:
            path.write_text(expected,encoding="utf-8")
