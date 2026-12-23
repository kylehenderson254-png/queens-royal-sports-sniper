"""Owner-only Discord alerts. Call only after the source journal commits."""
import http.client
import json
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor

pool=ThreadPoolExecutor(max_workers=1)
log=logging.getLogger("paper.alerts")
ct=ZoneInfo("America/Chicago")


def deliver(path,content):
    for attempt in range(2):
        connection=None
        try:
            connection=http.client.HTTPSConnection("discord.com",timeout=4)
            connection.request("POST",path,json.dumps({"content":content,"allowed_mentions":{"parse":[]}}),
                               {"Content-Type":"application/json","User-Agent":"RoyalPaper/1.0"})
            response=connection.getresponse()
            if response.status in (200,204):
                log.info("Paper alert accepted")
                return True
            if response.status==429 and not attempt:
                delay=float(response.getheader("Retry-After","3"))
                if 0<=delay<=60:
                    time.sleep(delay+0.2)
                    continue
            log.warning("Paper alert HTTP %d",response.status)
            return False
        except Exception as exc:
            log.warning("Paper alert unconfirmed %s",type(exc).__name__)
            return False
        finally:
            if connection: connection.close()


def queue(url,bot,lines):
    if not url or not lines: return
    match=re.fullmatch(r"https://discord\.com(/api/webhooks/[0-9]+/[A-Za-z0-9_-]+)",url)
    if not match:
        log.warning("Invalid paper webhook configuration")
        return
    header=datetime.now(ct).strftime("%b %d %H:%M %Z")+" · Activity · "+bot
    content=header
    for line in dict.fromkeys(lines):
        if len(content)+len(line)>1900:
            pool.submit(deliver,match[1],content)
            content=header
        content+="\n"+line[:300]
    pool.submit(deliver,match[1],content)


def sports(url,events):
    if not url: return
    try:
        lines=[]
        for r,status in events:
            if r["sport"] not in ("NFL","NCAAF","NBA") or r["kind"] not in ("WINNER","SPREAD"):
                continue
            start=datetime.fromisoformat(r["start"].replace("Z","+00:00")).astimezone(ct)
            pick=re.sub(r"[^a-zA-Z0-9 .'-]","",r["selection"])[:75]
            line=f" home line {float(r['line']):+g}" if r["kind"]=="SPREAD" else ""
            color={"PICK":"🔵","WIN":"🟢","LOSS":"🔴"}.get(status,"⚪")
            lines.append(f"{color} {start:%b %d %H:%M %Z} {r['sport']} {r['kind']} {pick}{line} · {status}")
        queue(url,"Sports",lines)
    except Exception as exc:
        log.warning("Sports alert skipped %s",type(exc).__name__)
