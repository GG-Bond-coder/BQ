"""One bounded BaoStock process; stdout may contain vendor diagnostics."""
import json
from pathlib import Path
import sys
from personal_quant.data.providers import BaoStockProvider


def fetch(kind, start, end, code=None):
    provider = BaoStockProvider(allow_network=True)
    if kind == "stock-history":
        if not code:
            raise ValueError("--code required")
        return provider.stock_history(code,start,end or start)
    if kind == "stock-daily": return provider.stock_daily(start)
    if kind == "etf-daily": return provider.etf_daily(start)
    return provider.trade_dates(start,end or start)


if __name__ == "__main__":
    spec = json.loads(sys.argv[1])
    result = fetch(spec['kind'],spec['start'],spec['end'],spec.get('code'))
    Path(spec['output']).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
