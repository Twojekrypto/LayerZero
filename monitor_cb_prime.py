#!/usr/bin/env python3
"""
Monitor Coinbase Prime wallet ZRO transfers and send Discord alerts.
Classifies transfers as BUY (incoming), SELL (to CEX), or TRANSFER (internal).

Runs hourly via GitHub Actions alongside refresh_balances.py.
"""
import json, os, time
from urllib.request import urlopen, Request
from cex_addresses import KNOWN_CEX_ADDRESSES
from utils import atomic_json_dump, fetch_json, get_api_key

API_KEY = get_api_key()
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_CB_WEBHOOK_URL", "")
ZRO_CONTRACT = "0x6985884c4392d348587b19cb9eaaf157f13271cd"
COINBASE_PRIME_HUB = "0xcd531ae9efcce479654c4926dec5f6209531ca7b"

DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(DIR, "zro_data.json")
STATE_PATH = os.path.join(DIR, "cb_monitor_state.json")

KNOWN_CEX = KNOWN_CEX_ADDRESSES

MIN_ALERT_AMOUNT = 50_000  # Only alert for transfers >= 50K ZRO

# Known DEX/protocol contracts seen as transfer counterparties
KNOWN_CONTRACTS = {
    "0x9008d19f58aabd9ed0d60971565aa8510560ab41": "CoW Swap",
}

# Known internal/rebalancing wallets — no Discord alerts, type=INTERNAL
EXCLUDE_ADDRS = {
    "0x26cc9d27b6dfa373a7a470839e4cf5220a22be02",  # Internal rebalancing
    "0xd23b59111d168760c8eea27b01cf8f21369a7040",  # Internal rebalancing
    "0x94e19e5c29a75b1b1bdcf247bb55425ca7d319d4",  # Internal rebalancing
    "0x1e51767f345b1a7404fac03828e02a3fbceb4c95",  # Internal rebalancing
    "0xeb2629a2734e272bcc07bda959863f316f4bd4cf",  # Internal rebalancing
}


def get_zro_price():
    try:
        data = fetch_json("https://api.coingecko.com/api/v3/simple/price?ids=layerzero&vs_currencies=usd")
        if data and "layerzero" in data:
            return data["layerzero"]["usd"]
    except Exception:
        pass
    return None


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as f:
            return json.load(f)
    return {"last_block": 0, "seen_txs": []}


def save_state(state):
    # Keep only last 500 TX hashes to avoid unbounded growth
    state["seen_txs"] = state["seen_txs"][-2000:]
    atomic_json_dump(state, STATE_PATH)


def send_discord(embed):
    if not DISCORD_WEBHOOK_URL:
        print(f"  ⚠️ No webhook — skipping: {embed.get('title', '')}")
        return
    payload = json.dumps({"embeds": [embed]}).encode("utf-8")
    try:
        req = Request(DISCORD_WEBHOOK_URL, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "ZRO-Dashboard/1.0")
        with urlopen(req, timeout=10) as resp:
            if resp.status in (200, 204):
                print(f"  ✅ Alert sent: {embed.get('title', '')}")
            else:
                print(f"  ⚠️ Webhook returned {resp.status}")
    except Exception as e:
        print(f"  ❌ Webhook error: {type(e).__name__}")
    time.sleep(1.5)  # Rate limit


def fmt(n):
    if abs(n) >= 1e6:
        return f"{n/1e6:,.2f}M"
    if abs(n) >= 1e3:
        return f"{n/1e3:,.1f}K"
    return f"{n:,.0f}"


def fmt_usd(n):
    if n is None:
        return ""
    if abs(n) >= 1e6:
        return f"${n/1e6:,.2f}M"
    if abs(n) >= 1e3:
        return f"${n/1e3:,.1f}K"
    return f"${n:,.0f}"


def short_addr(addr):
    return addr[:6] + "…" + addr[-4:]


def main():
    if not API_KEY:
        print("❌ ETHERSCAN_API_KEY not set")
        return

    # Load CB Prime wallet addresses
    with open(DATA_PATH) as f:
        data = json.load(f)

    cb_addrs = set()
    cb_balances = {}
    for h in data["top_holders"]:
        if h.get("label") == "Coinbase Prime Investor" or h.get("cb_funded"):
            addr = h["address"].lower()
            cb_addrs.add(addr)
            cb_balances[addr] = sum(h.get("balances", {}).values())

    # NOTE: Hub (0xcd531a...) is NOT monitored — it's a distribution point.
    # Only labeled Coinbase Prime Investor wallets trigger alerts.

    print(f"🏦 Coinbase Prime Transfer Monitor")
    print(f"   Monitoring {len(cb_addrs)} wallets")

    state = load_state()
    seen = set(state.get("seen_txs", []))
    start_block = state.get("last_block", 0)

    # If first run, start from recent blocks only (last ~2 hours ≈ 600 blocks)
    if start_block == 0:
        # Get latest block number
        url = f"https://api.etherscan.io/v2/api?chainid=1&module=proxy&action=eth_blockNumber&apikey={API_KEY}"
        resp = fetch_json(url)
        if resp and resp.get("result"):
            try:
                latest = int(resp["result"], 16)
            except (ValueError, TypeError):
                print("   ⚠️ Could not get block number: invalid response")
                return
            start_block = latest - 7200  # ~24 hours back
            print(f"   First run — starting from block {start_block}")

    # Fetch ZRO token transfers for each CB Prime wallet (recent only)
    price = get_zro_price()
    print(f"   ZRO price: ${price:.2f}" if price else "   ZRO price: unavailable")

    all_transfers = []
    checked = 0
    # Scan all CB Prime wallets + the Hub to capture Hub→wallet transfers
    scan_addrs = cb_addrs | {COINBASE_PRIME_HUB}
    for addr in scan_addrs:
        url = (
            f"https://api.etherscan.io/v2/api?chainid=1"
            f"&module=account&action=tokentx"
            f"&address={addr}"
            f"&contractaddress={ZRO_CONTRACT}"
            f"&startblock={start_block}&endblock=99999999"
            f"&page=1&offset=50&sort=desc"
            f"&apikey={API_KEY}"
        )
        resp = fetch_json(url)
        if resp and resp.get("status") == "1" and resp.get("result"):
            for tx in resp["result"]:
                tx_hash = tx.get("hash", "")
                if tx_hash in seen:
                    continue
                value = int(tx.get("value", "0")) / 1e18
                if value < MIN_ALERT_AMOUNT:
                    continue
                all_transfers.append(tx)
        checked += 1
        time.sleep(0.25)

    print(f"   Checked {checked} wallets, found {len(all_transfers)} new transfers")

    # Deduplicate by TX hash (same TX might appear for sender and receiver)
    unique_txs = {}
    for tx in all_transfers:
        h = tx["hash"]
        if h not in unique_txs:
            unique_txs[h] = tx

    # Process and classify
    alerts_sent = 0
    max_block = start_block
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # Build label map for persistence
    label_map = {}
    for h in data["top_holders"]:
        addr = h["address"].lower()
        if h.get("label") == "Coinbase Prime Investor":
            idx = sorted(cb_addrs).index(addr) + 1 if addr in cb_addrs else 0
            label_map[addr] = f"Investor #{idx}" if idx else h.get("label", "")
        elif h.get("label"):
            label_map[addr] = h["label"]
    label_map[COINBASE_PRIME_HUB] = "Coinbase Prime"
    for cex_addr, cex_name in KNOWN_CEX.items():
        label_map[cex_addr] = cex_name
    for contract_addr, contract_name in KNOWN_CONTRACTS.items():
        label_map[contract_addr] = contract_name

    new_transfers = []  # Accumulate for persistence

    # Auto-detect internal wallets: >90% transfers only with Hub
    def is_internal_wallet(addr):
        if addr in EXCLUDE_ADDRS:
            return True
        history = [t for t in data.get("cb_prime_transfers", [])
                   if t["from"] == addr or t["to"] == addr]
        if len(history) < 5:  # Not enough data to judge
            return False
        hub_only = sum(1 for t in history
                       if (t["from"] == addr and t["to"] == COINBASE_PRIME_HUB) or
                          (t["to"] == addr and t["from"] == COINBASE_PRIME_HUB))
        ratio = hub_only / len(history)
        if ratio >= 0.9:
            print(f"   🔇 {addr[:10]}… auto-detected as internal ({hub_only}/{len(history)} = {ratio:.0%} Hub-only)")
            return True
        return False

    for tx_hash, tx in sorted(unique_txs.items(), key=lambda x: int(x[1].get("blockNumber", "0"))):
        from_addr = tx.get("from", "").lower()
        to_addr = tx.get("to", "").lower()
        value = int(tx.get("value", "0")) / 1e18
        block = int(tx.get("blockNumber", "0"))
        timestamp = int(tx.get("timeStamp", "0"))
        max_block = max(max_block, block)

        usd_val = fmt_usd(value * price) if price else ""
        etherscan_tx = f"https://etherscan.io/tx/{tx_hash}"

        from_is_cb = from_addr in cb_addrs
        to_is_cb = to_addr in cb_addrs
        to_is_cex = to_addr in KNOWN_CEX
        from_is_cex = from_addr in KNOWN_CEX
        from_is_hub = from_addr == COINBASE_PRIME_HUB

        # Skip excluded/internal wallets for alerts (still persist)
        skip_alert = is_internal_wallet(from_addr) or is_internal_wallet(to_addr)

        # Classify
        transfer_type = None
        if from_is_cb and to_is_cb:
            # Internal transfer between CB Prime wallets
            alert_type = "TRANSFER"
            transfer_type = "TRANSFER"
            color = 0x0052FF
            title = "🔄 Coinbase Prime — TRANSFER"
            desc = "ZRO moved **between Coinbase Prime wallets**"
            footer = "ZRO Coinbase Prime Alert • Internal Rebalance"
            fields = [
                {"name": "From", "value": f"[`{short_addr(from_addr)}`](https://etherscan.io/address/{from_addr})\nCB Prime", "inline": True},
                {"name": "Amount", "value": f"**{fmt(value)} ZRO**\n({usd_val})" if usd_val else f"**{fmt(value)} ZRO**", "inline": True},
                {"name": "To", "value": f"[`{short_addr(to_addr)}`](https://etherscan.io/address/{to_addr})\nCB Prime", "inline": True},
            ]
        elif from_is_cb and to_is_cex:
            # Sell — CB Prime sends to CEX
            cex_name = KNOWN_CEX.get(to_addr, "Exchange")
            alert_type = "SELL"
            transfer_type = "SELL"
            color = 0xFF4444
            title = "🔴 Coinbase Prime — SELL"
            desc = f"CB Prime wallet **sent ZRO to {cex_name}**"
            footer = "ZRO Coinbase Prime Alert • ⚠️ Potential Sell Pressure"
            new_bal = cb_balances.get(from_addr, 0) - value
            bal_usd = fmt_usd(new_bal * price) if price else ""
            fields = [
                {"name": "Wallet", "value": f"[`{short_addr(from_addr)}`](https://etherscan.io/address/{from_addr})", "inline": True},
                {"name": "Amount", "value": f"**-{fmt(value)} ZRO**\n({usd_val})" if usd_val else f"**-{fmt(value)} ZRO**", "inline": True},
                {"name": "Est. Balance", "value": f"{fmt(new_bal)} ZRO\n({bal_usd})" if bal_usd else f"{fmt(new_bal)} ZRO", "inline": True},
                {"name": "Destination", "value": f"🏦 [`{cex_name}`](https://etherscan.io/address/{to_addr})", "inline": True},
            ]
        elif from_is_cb and not to_is_cb:
            # Outgoing to unknown — could be OTC or other
            alert_type = "TRANSFER"
            transfer_type = "OUTFLOW"
            color = 0xFFA500
            title = "🟠 Coinbase Prime — OUTFLOW"
            desc = "CB Prime wallet **sent ZRO to external address**"
            footer = "ZRO Coinbase Prime Alert • External Transfer"
            fields = [
                {"name": "From", "value": f"[`{short_addr(from_addr)}`](https://etherscan.io/address/{from_addr})\nCB Prime", "inline": True},
                {"name": "Amount", "value": f"**-{fmt(value)} ZRO**\n({usd_val})" if usd_val else f"**-{fmt(value)} ZRO**", "inline": True},
                {"name": "To", "value": f"[`{short_addr(to_addr)}`](https://etherscan.io/address/{to_addr})", "inline": True},
            ]
        elif from_is_hub and not to_is_cb:
            # Hub sends to an address that is NOT a tracked investor — this is a
            # distribution to an unknown/new recipient, not an investor BUY.
            alert_type = "TRANSFER"
            transfer_type = "DISTRIBUTION"
            color = 0xA78BFA
            title = "🟣 Coinbase Prime — DISTRIBUTION"
            desc = "CB Prime hub **sent ZRO to an untracked address** (possible new investor)"
            footer = "ZRO Coinbase Prime Alert • Hub Distribution"
            fields = [
                {"name": "From", "value": f"[`{short_addr(from_addr)}`](https://etherscan.io/address/{from_addr})\nCB Prime Hub", "inline": True},
                {"name": "Amount", "value": f"**{fmt(value)} ZRO**\n({usd_val})" if usd_val else f"**{fmt(value)} ZRO**", "inline": True},
                {"name": "To", "value": f"[`{short_addr(to_addr)}`](https://etherscan.io/address/{to_addr})", "inline": True},
            ]
        elif to_is_cb and (from_is_cex or from_is_hub):
            # Buy — CB Prime investor receives from CEX or hub
            source_name = KNOWN_CEX.get(from_addr, "Coinbase Prime 1" if from_is_hub else "Unknown")
            alert_type = "BUY"
            transfer_type = "BUY"
            color = 0x00D395
            title = "🟢 Coinbase Prime — BUY"
            desc = f"CB Prime wallet **received ZRO** from {source_name}"
            footer = "ZRO Coinbase Prime Alert • Institutional Flow Monitor"
            new_bal = cb_balances.get(to_addr, 0) + value
            bal_usd = fmt_usd(new_bal * price) if price else ""
            fields = [
                {"name": "Wallet", "value": f"[`{short_addr(to_addr)}`](https://etherscan.io/address/{to_addr})", "inline": True},
                {"name": "Amount", "value": f"**+{fmt(value)} ZRO**\n({usd_val})" if usd_val else f"**+{fmt(value)} ZRO**", "inline": True},
                {"name": "New Balance", "value": f"{fmt(new_bal)} ZRO\n({bal_usd})" if bal_usd else f"{fmt(new_bal)} ZRO", "inline": True},
                {"name": "Source", "value": f"[`{source_name}`](https://etherscan.io/address/{from_addr})", "inline": True},
            ]
        elif to_is_cb:
            # Inflow from unknown / DEX
            source_label = label_map.get(from_addr, "")
            alert_type = "BUY"
            transfer_type = "INFLOW"
            color = 0x00D395
            title = "🟢 Coinbase Prime — INFLOW"
            desc = f"CB Prime wallet **received ZRO**{f' via {source_label}' if source_label else ''}"
            footer = "ZRO Coinbase Prime Alert • Institutional Flow Monitor"
            fields = [
                {"name": "Wallet", "value": f"[`{short_addr(to_addr)}`](https://etherscan.io/address/{to_addr})", "inline": True},
                {"name": "Amount", "value": f"**+{fmt(value)} ZRO**\n({usd_val})" if usd_val else f"**+{fmt(value)} ZRO**", "inline": True},
                {"name": "From", "value": f"[`{short_addr(from_addr)}`](https://etherscan.io/address/{from_addr})" + (f"\n{source_label}" if source_label else ""), "inline": True},
            ]
        else:
            continue  # Not relevant

        # Add TX link
        fields.append({"name": "TX", "value": f"[`View on Etherscan`]({etherscan_tx})", "inline": True})

        embed = {
            "title": title,
            "description": desc,
            "color": color,
            "fields": fields,
            "thumbnail": {"url": "https://assets.coingecko.com/coins/images/28206/small/ftxG9_TJ_400x400.jpeg"},
            "footer": {"text": footer},
            "timestamp": now,
        }

        if not skip_alert:
            send_discord(embed)
            alerts_sent += 1
        else:
            print(f"   🔇 Skipped alert for internal wallet TX: {tx_hash[:12]}…")
        seen.add(tx_hash)

        # Build transfer record for persistence
        if transfer_type:
            new_transfers.append({
                "hash": tx_hash,
                "from": from_addr,
                "to": to_addr,
                "from_label": label_map.get(from_addr, ""),
                "to_label": label_map.get(to_addr, ""),
                "value": round(value, 2),
                "timestamp": timestamp,
                "type": "INTERNAL" if skip_alert else transfer_type,
            })

    # Persist new transfers to zro_data.json
    if new_transfers:
        existing = data.get("cb_prime_transfers", [])
        existing_hashes = {t["hash"] for t in existing}
        added = [t for t in new_transfers if t["hash"] not in existing_hashes]
        if added:
            existing.extend(added)
            existing.sort(key=lambda t: t["timestamp"], reverse=True)
            # Keep last 1000
            data["cb_prime_transfers"] = existing[-1000:]
            atomic_json_dump(data, DATA_PATH)
            print(f"   💾 Saved {len(added)} new transfers to zro_data.json (total: {len(data['cb_prime_transfers'])})")

    # Save state
    state["last_block"] = max_block if max_block > 0 else start_block
    state["seen_txs"] = list(seen)
    save_state(state)

    print(f"\n✅ Done! Alerts sent: {alerts_sent}")
    print(f"   State saved (last_block: {state['last_block']})")


if __name__ == "__main__":
    main()
