"""Report evidence age without auto-removal or changing catalog data."""
import json
from datetime import date, datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def review(entries, today, max_age=90):
    result=[]
    for e in entries:
        age=(today-date.fromisoformat(e["verified_on"])).days
        if age<0:
            raise ValueError("Future evidence date")
        if age>max_age:
            result.append({"url":e["url"],"age_days":age,"review":"refresh-required"})
    return result
if __name__=="__main__":
    entries=json.loads((ROOT/"data/entries.json").read_text(encoding="utf-8"))
    print(json.dumps({"checked":len(entries),"stale":review(entries,datetime.now(timezone.utc).date())},indent=2))
