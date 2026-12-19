#!/usr/bin/env python3
"""
Hourly balance refresh for ZRO dashboard.

1. Refreshes live balances for top 500 holders via RPC and Etherscan
2. Watches Token Unlocks wallet for new outgoing transfers (discover new wallets)
3. Preserves all existing labels and types

Designed to run every hour via GitHub Actions.
"""
import argparse, json, os, re, time
from urllib.request import urlopen, Request
from utils import atomic_json_dump, fetch_json, get_api_key
from auto_label import KNOWN_CEX_ADDRESSES

API_KEY = get_api_key()
ZRO_CONTRACT = "0x6985884c4392d348587b19cb9eaaf157f13271cd"
DECIMALS = 18
TOP_N = 500  # Refresh top N holders by balance
ARBITRUM_TOP_N = 100
UNLOCK_WALLET = "0x637ca60dfb4d3acbd2ba65aaed9c6ca564bbf7bf"  # LayerZero: Token Unlocks
MIN_BALANCE_FOR_TRACK = 10_000  # Only add new wallets with > 10K ZRO

DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(DIR, "zro_data.json")

CHAINS = {
    "ethereum":  1,
    "arbitrum":  42161,
    "base":      8453,
    "bsc":       56,
    "optimism":  10,
    "polygon":   137,
    "avalanche": 43114,
}





BALANCE_RPC_URLS = {
    "ethereum": "https://ethereum-rpc.publicnode.com",
    "arbitrum": "https://arbitrum-one-rpc.publicnode.com",
}
RPC_BATCH_SIZE = 25
BALANCE_OF_SELECTOR = "0x70a08231"


def fetch_rpc_balance_batch(chain, addresses):
    """Read ERC-20 balanceOf on one chain. Errors are absent, never zero."""
    indexed = {i: addr for i, addr in enumerate(addresses) if re.fullmatch(r"0x[0-9a-f]{40}", addr)}
    if not indexed:
        return {}
    payload = [
        {"jsonrpc": "2.0", "id": i, "method": "eth_call", "params": [
            {"to": ZRO_CONTRACT, "data": BALANCE_OF_SELECTOR + addr[2:].zfill(64)}, "latest",
        ]}
        for i, addr in indexed.items()
    ]
    request = Request(BALANCE_RPC_URLS[chain], data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "User-Agent": "ZRO-Dashboard/1.0"})
    try:
        with urlopen(request, timeout=10) as response:
            replies = json.load(response)
    except (OSError, ValueError):
        return {}
    if not isinstance(replies, list):
        return {}

    balances = {}
    seen = set()
    for reply in replies:
        if not isinstance(reply, dict):
            continue
        i = reply.get("id")
        if type(i) is not int or i not in indexed:
            continue
        address = indexed[i]
        if i in seen:
            balances.pop(address, None)
            continue
        seen.add(i)
        value = reply.get("result")
        if "error" not in reply and isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", value):
            balances[address] = int(value, 16) / (10 ** DECIMALS)
    return balances


def fetch_rpc_balances(holders):
    balances_by_chain = {}
    for chain in BALANCE_RPC_URLS:
        addresses = list(dict.fromkeys(
            holder["address"].lower() for holder in holders
            if chain == "ethereum" or chain in holder.get("balances", {})
        ))
        chain_balances = {}
        for start in range(0, len(addresses), RPC_BATCH_SIZE):
            if start:
                time.sleep(0.25)
            chain_balances.update(fetch_rpc_balance_batch(chain, addresses[start:start + RPC_BATCH_SIZE]))
        print(f"   {chain}: RPC returned {len(chain_balances)}/{len(addresses)} balances")
        balances_by_chain[chain] = chain_balances
    return balances_by_chain


def get_token_balance(address, chain_id=1):
    """Get live ZRO balance for an address on a specific chain."""
    if not API_KEY:
        return None
    url = (
        f"https://api.etherscan.io/v2/api?chainid={chain_id}"
        f"&module=account&action=tokenbalance"
        f"&contractaddress={ZRO_CONTRACT}"
        f"&address={address}&tag=latest"
        f"&apikey={API_KEY}"
    )
    data = fetch_json(url)
    if isinstance(data, dict) and data.get("status") == "1":
        raw = data.get("result")
        if isinstance(raw, str) and re.fullmatch(r"[0-9]+", raw):
            return int(raw) / (10 ** DECIMALS)
    return None


def get_recent_unlock_transfers(since_hours=2):
    """Get recent ZRO transfers FROM the Token Unlocks wallet.
    Returns list of {to_address, value} for transfers in the last N hours."""
    if not API_KEY:
        return []
    cutoff = int(time.time()) - (since_hours * 3600)
    url = (
        f"https://api.etherscan.io/v2/api?chainid=1"
        f"&module=account&action=tokentx"
        f"&address={UNLOCK_WALLET}"
        f"&contractaddress={ZRO_CONTRACT}"
        f"&page=1&offset=100&sort=desc"
        f"&apikey={API_KEY}"
    )
    data = fetch_json(url)
    if not data or data.get("status") != "1" or not data.get("result"):
        return []

    new_recipients = []
    for tx in data["result"]:
        ts = int(tx.get("timeStamp", 0))
        if ts < cutoff:
            break
        from_addr = tx.get("from", "").lower()
        to_addr = tx.get("to", "").lower()
        value = int(tx.get("value", "0")) / (10 ** DECIMALS)
        # Only outgoing transfers from Unlock wallet
        if from_addr == UNLOCK_WALLET.lower() and value >= MIN_BALANCE_FOR_TRACK:
            new_recipients.append({"address": to_addr, "value": value})

    return new_recipients


def check_sources():
    """Probe the real balance and flow readers without scanning or saving a snapshot."""
    from generate_flows import get_current_block, get_zro_transfers

    results = {}
    for chain in BALANCE_RPC_URLS:
        rpc_ok = UNLOCK_WALLET in fetch_rpc_balance_batch(chain, [UNLOCK_WALLET])
        chain_id = CHAINS[chain]
        block = get_current_block(chain_id) if API_KEY else 0
        flows_ok = False
        if block > 0:
            time.sleep(0.35)
            try:
                # Even an empty transfer list is valid for this single block.
                get_zro_transfers(UNLOCK_WALLET, chain, chain_id, block, block)
                flows_ok = True
            except RuntimeError as error:
                print(f"::warning::{error}")
        results[chain] = (rpc_ok, flows_ok)
    return results


def main(*, allow_unavailable=False):
    with open(DATA_PATH) as f:
        data = json.load(f)

    holders = data.get("top_holders", [])
    print(f"🔄 ZRO Balance Refresh")
    print(f"   Total holders in data: {len(holders)}")
    
    # Enforce CEX labels immediately upon load
    for h in holders:
        addr = h["address"].lower()
        if addr in KNOWN_CEX_ADDRESSES:
            if h.get("label") != KNOWN_CEX_ADDRESSES[addr]:
                h["label"] = KNOWN_CEX_ADDRESSES[addr]
                h["type"] = "CEX"

    # ── Step 1: Watch Token Unlocks for new recipients ──
    print(f"\n📡 Watching Token Unlocks for new transfers...")
    known_addrs = {h["address"].lower() for h in holders}
    new_transfers = get_recent_unlock_transfers(since_hours=2)
    new_count = 0

    for tx in new_transfers:
        if tx["address"] not in known_addrs:
            holders.append({
                "address": tx["address"],
                "balances": {"ethereum": round(tx["value"])},
                "label": "",
                "type": ""
            })
            known_addrs.add(tx["address"])
            new_count += 1
            print(f"   🆕 NEW: {tx['address'][:14]}... {tx['value']:,.0f} ZRO from Token Unlocks")

    if new_count == 0:
        print(f"   No new recipients found")
    else:
        print(f"   ➕ Added {new_count} new wallets")

    time.sleep(0.25)  # Rate limit pause

    # ── Step 2: Select top N by balance for refresh ──
    holders.sort(key=lambda x: sum(x.get("balances", {}).values()), reverse=True)
    top_holders = holders[:TOP_N]
    top_addresses = {holder["address"].lower() for holder in top_holders}
    arbitrum_holders = sorted(
        (holder for holder in holders if holder.get("balances", {}).get("arbitrum", 0) > 0),
        key=lambda holder: holder["balances"]["arbitrum"], reverse=True,
    )
    top_holders.extend(holder for holder in arbitrum_holders[:ARBITRUM_TOP_N]
                       if holder["address"].lower() not in top_addresses)
    print(f"\n🔄 Refreshing live balances for {len(top_holders)} holders (global + Arbitrum)...")
    rpc_balances = fetch_rpc_balances(top_holders)

    # Collect unique chains each holder has balances on
    updated = 0
    errors = 0
    etherscan_calls = 0
    rpc_successes = 0
    successful_requests = 0

    for i, h in enumerate(top_holders):
        addr = h["address"]
        old_balances = h.get("balances", {})

        try:
            # Determine which chains to check
            chains_to_check = list(old_balances.keys()) if old_balances else ["ethereum"]
            # Always include ethereum
            if "ethereum" not in chains_to_check:
                chains_to_check.append("ethereum")

            new_balances = {}
            for chain in chains_to_check:
                chain_id = CHAINS.get(chain)
                if not chain_id:
                    new_balances[chain] = old_balances.get(chain, 0)
                    continue

                bal = rpc_balances.get(chain, {}).get(addr.lower())
                if bal is not None:
                    rpc_successes += 1
                elif API_KEY:
                    bal = get_token_balance(addr, chain_id)
                    etherscan_calls += 1
                    time.sleep(0.35)

                if bal is not None:
                    successful_requests += 1
                    new_balances[chain] = round(bal)
                else:
                    # Keep old value on API error
                    new_balances[chain] = old_balances.get(chain, 0)
                    errors += 1

            # Check if balance changed
            old_total = sum(old_balances.values())
            new_total = sum(new_balances.values())
            if old_total != new_total:
                updated += 1
                diff = new_total - old_total
                label = h.get("label", "")
                sign = "+" if diff > 0 else ""
                if abs(diff) > 1000:
                    print(f"   {'📈' if diff > 0 else '📉'} {addr[:14]}... {label:20s} {old_total:>12,.0f} → {new_total:>12,.0f} ({sign}{diff:,.0f})")

            h["balances"] = new_balances
        except Exception as e:
            errors += 1
            print(f"   ❌ Error refreshing {addr[:14]}...: {type(e).__name__}")

        # Progress every 100
        if (i + 1) % 100 == 0:
            print(f"   ... {i+1}/{len(top_holders)} checked ({etherscan_calls} Etherscan balance calls)")

    # ── Step 3: Re-sort and save ──
    holders.sort(key=lambda x: sum(x.get("balances", {}).values()), reverse=True)

    # Auto-cleanup: remove zero-balance holders
    before_count = len(holders)
    holders = [h for h in holders if sum(h.get("balances", {}).values()) > 0]
    zero_removed = before_count - len(holders)
    if zero_removed:
        print(f"   🧹 Removed {zero_removed} zero-balance holders")

    # Auto-cleanup: remove duplicate addresses (keep first = highest balance)
    seen_addrs = set()
    deduped = []
    for h in holders:
        addr = h["address"].lower()
        if addr not in seen_addrs:
            seen_addrs.add(addr)
            deduped.append(h)
    dup_removed = len(holders) - len(deduped)
    if dup_removed:
        print(f"   🔄 Removed {dup_removed} duplicate holders")
    holders = deduped

    if successful_requests == 0:
        message = "No balance requests succeeded; preserving previous snapshot and timestamps"
        if allow_unavailable:
            print(f"::warning title=Balance refresh skipped::{message}")
            return
        raise RuntimeError(message)

    data["top_holders"] = holders
    data["meta"]["generated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ")
    data["meta"]["balance_coverage"] = {"successful_requests": successful_requests, "failed_requests": errors,
                                        "partial": errors > 0, "top_n": TOP_N, "arbitrum_top_n": ARBITRUM_TOP_N}
    data["meta"]["balances_updated"] = data["meta"]["generated"]

    # Sync labels in flows data
    label_map = {h["address"].lower(): {"label": h.get("label", ""), "type": h.get("type", "")}
                 for h in holders if h.get("label")}
    for period_data in data.get("flows", {}).values():
        for flow_type in ["accumulators", "sellers"]:
            for item in period_data.get(flow_type, []):
                addr = item["address"].lower()
                if addr in label_map:
                    item["label"] = label_map[addr]["label"]
                    item["type"] = label_map[addr]["type"]

    atomic_json_dump(data, DATA_PATH)

    print(f"\n✅ Done!")
    print(f"   Etherscan balance calls: {etherscan_calls}")
    print(f"   Successful RPC balance reads: {rpc_successes}")
    print(f"   Balances updated: {updated}")
    print(f"   API errors: {errors}")
    print(f"   New wallets discovered: {new_count}")
    print(f"   Generated: {data['meta']['generated']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-unavailable", action="store_true",
                        help="Warn instead of failing if all balance providers are unavailable.")
    parser.add_argument("--check-sources", action="store_true", help="Probe ETH/ARB without writing files.")
    args = parser.parse_args()
    if args.check_sources:
        results = check_sources()
        lines = ["| Network | RPC balances | Etherscan transfers |", "| --- | --- | --- |"]
        for chain, (rpc_ok, flows_ok) in results.items():
            lines.append(f"| {chain} | {'OK' if rpc_ok else 'Unavailable'} | {'OK' if flows_ok else 'Unavailable'} |")
            if not (rpc_ok and flows_ok):
                print(f"::warning::{chain}: provider coverage is incomplete. See the diagnostic summary.")
        report = "\n".join(lines)
        print(report)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                print(report, file=summary)
        if not any(any(pair) for pair in results.values()):
            raise SystemExit("No ETH/ARB provider responded successfully")
    else:
        main(allow_unavailable=args.allow_unavailable)
