#!/usr/bin/env python3
"""
Auto-detect Fresh & New Institutional Wallets + Coinbase Prime Investors.
For every ZRO holder with >10K balance that has no label yet,
check Etherscan for their wallet creation date (first TX or contract creation).

Detection logic:
  1. Skip already-labeled wallets (CEX, FRESH, UNLOCK, CUSTODY, etc.)
  2. For CONTRACTS: check contract creation timestamp (not first exec TX!)
     - If deployed by known institutional deployer → label NEW_INST
     - Otherwise → label FRESH
  3. For EOAs: check first-ever transaction timestamp → label FRESH
  4. Only wallets created in last 30 days qualify
"""
import json, os, time
from urllib.request import urlopen, Request
from cex_addresses import KNOWN_CEX_ADDRESSES, KNOWN_COINBASE_ADDRESSES
from fresh_wallet_utils import (
    CHAIN_KEY_TO_ID,
    SUPPORTED_CHAINS,
    analyze_cex_interactions,
    apply_fresh_profile,
    get_first_activity_timestamp_multichain,
    get_latest_zro_transfer_context_multichain,
)
from utils import atomic_json_dump, fetch_json, get_api_key

API_KEY = get_api_key()
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
MIN_BALANCE_FOR_CHECK = 10_000  # Only check wallets with >10K ZRO
FRESH_AGE_DAYS = 30  # Wallet younger than this = FRESH
FRESH_LABEL_TTL_DAYS = 60  # FRESH label expires this many days after wallet creation

# Known multi-sig deployers — wallets created by these are institutional
KNOWN_DEPLOYERS = {
    "0x5e2e302ba028f33845fcb107dd8a6b55f42e92a0",  # BitGo deployer
    "0x41274f7674333a7e5b3215e4c7af51eb4cc7cedb",  # Gnosis Safe deployer (LZ)
}

# Coinbase Prime custody hub addresses — wallets funded by these are institutional investors
COINBASE_PRIME_HUBS = {
    "0xcd531ae9efcce479654c4926dec5f6209531ca7b",  # Coinbase Prime 1 (Etherscan-labeled)
}
ZRO_CONTRACT = "0x6985884c4392d348587b19cb9eaaf157f13271cd"
CB_MIN_RECEIVED = 50_000  # Min ZRO received from CB Prime to qualify
CB_MIN_BALANCE = 100_000  # Min current balance to label

# Manually excluded internal Coinbase wallets (frequent CB Prime ↔ Coinbase transfers)
COINBASE_INTERNAL_EXCLUDE = {
    "0x26cc9d27b6dfa373a7a470839e4cf5220a22be02",
    "0xd23b59111d168760c8eea27b01cf8f21369a7040",
    "0x94e19e5c29a75b1b1bdcf247bb55425ca7d319d4",
    "0x1e51767f345b1a7404fac03828e02a3fbceb4c95",
    "0xaeee6e35eb33a464a82a51dbf52e85da137b6bcc",
    "0x3fceb80de2a6fd3b46ab792f22858bbb24dd9e41",

    "0x9e17093991868768613dae0e857437076eef0ee9",  # CB Prime operational (688K ZRO, 27 tx)
}

# Known Coinbase exchange hot wallets — used to detect internal shuttle wallets
KNOWN_COINBASE_WALLETS = KNOWN_COINBASE_ADDRESSES | COINBASE_PRIME_HUBS

DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(DIR, "zro_data.json")
CACHE_PATH = os.path.join(DIR, "fresh_cache.json")


def load_cache():
    """Load cached wallet age results to avoid redundant API calls."""
    if os.path.exists(CACHE_PATH):
        with open(CACHE_PATH) as f:
            return json.load(f)
    return {}


def save_cache(cache):
    """Save wallet age cache."""
    atomic_json_dump(cache, CACHE_PATH)


def is_fresh_wallet(holder):
    return holder.get("type") == "FRESH" or holder.get("label") == "Fresh Wallet" or holder.get("fresh") is True


# Every holder field owned by the fresh-wallet pipeline; removed on expiry.
FRESH_METADATA_KEYS = (
    "label", "type", "fresh", "label_manual", "label_source", "funded_by",
    "fresh_profile", "fresh_profile_label", "fresh_profile_reason",
    "fresh_signal", "fresh_signal_label", "fresh_signal_score",
    "fresh_retention_ratio", "fresh_net_accumulation",
    "fresh_total_in_value", "fresh_total_out_value",
    "fresh_total_in_count", "fresh_total_out_count",
    "fresh_outbound_counterparties", "fresh_outbound_ratio",
    "fresh_cex_outbound_ratio", "fresh_cex_score",
    "fresh_cex_in_count", "fresh_cex_out_count", "fresh_cex_touch_count",
    "fresh_cex_in_value", "fresh_cex_out_value",
)


def apply_fresh_wallet_label(holder, created_ts=None):
    holder["label"] = "Fresh Wallet"
    holder["type"] = "FRESH"
    holder["fresh"] = True
    # Auto-applied label: survives merges via the preserve pipeline but stays
    # eligible for aging. Only label_source == "manual" is exempt from expiry.
    holder["label_source"] = "auto_fresh"
    holder.setdefault("fresh_profile", "independent")
    holder.setdefault("fresh_profile_label", "Independent")
    holder.setdefault("fresh_profile_reason", "independent")
    if created_ts and not holder.get("wallet_created"):
        holder["wallet_created"] = created_ts


def get_funding_source(address, label_map):
    """Check who sent ZRO to this address. Returns (label, last_flow_ts, last_flow_amount).
    last_flow_amount is positive for inflows, negative for outflows."""
    best, last_flow_ts, last_flow_amount, _chain_id, _chain_name = get_latest_zro_transfer_context_multichain(
        address,
        ZRO_CONTRACT,
        API_KEY,
        label_map=label_map,
        max_per_chain=20,
    )
    return best, last_flow_ts, last_flow_amount


def _has_code_on_chain(address, chain_id):
    url = (
        f"https://api.etherscan.io/v2/api?chainid={chain_id}"
        f"&module=proxy&action=eth_getCode"
        f"&address={address}&tag=latest"
        f"&apikey={API_KEY}"
    )
    data = fetch_json(url)
    if data and data.get("result"):
        code = data["result"]
        return code != "0x" and len(code) > 2
    return False


def is_contract(address, balances=None):
    """Check if an address is a contract on any chain where it holds ZRO.

    Safes/multisigs deployed on L2s have no code on Ethereum, so checking
    chainid=1 only would misclassify them as EOAs. Returns
    (is_contract, chain_id_where_code_found).
    """
    chain_ids = [1]
    for key, bal in (balances or {}).items():
        cid = CHAIN_KEY_TO_ID.get(key)
        if cid and cid != 1 and (bal or 0) > 0:
            chain_ids.append(cid)
    for cid in chain_ids:
        if _has_code_on_chain(address, cid):
            return True, cid
        time.sleep(0.22)
    return False, None


def get_contract_creation_timestamp(address, chain_id=1):
    """Get the contract creation timestamp on the given chain.
    Uses the contract creation TX to determine when the contract was deployed."""
    url = (
        f"https://api.etherscan.io/v2/api?chainid={chain_id}"
        f"&module=contract&action=getcontractcreation"
        f"&contractaddresses={address}"
        f"&apikey={API_KEY}"
    )
    data = fetch_json(url)
    if data and data.get("status") == "1" and data.get("result"):
        result = data["result"][0]
        deployer = result.get("contractCreator", "").lower()
        tx_hash = result.get("txHash", "")

        # Get the TX timestamp: block number from tx, then block timestamp
        if tx_hash:
            tx_url = (
                f"https://api.etherscan.io/v2/api?chainid={chain_id}"
                f"&module=proxy&action=eth_getTransactionByHash"
                f"&txhash={tx_hash}"
                f"&apikey={API_KEY}"
            )
            tx_data = fetch_json(tx_url)
            if tx_data and tx_data.get("result"):
                block_hex = tx_data["result"].get("blockNumber", "0x0")
                block_num = int(block_hex, 16)
                time.sleep(0.25)
                block_url = (
                    f"https://api.etherscan.io/v2/api?chainid={chain_id}"
                    f"&module=block&action=getblockreward"
                    f"&blockno={block_num}"
                    f"&apikey={API_KEY}"
                )
                block_data = fetch_json(block_url)
                if block_data and block_data.get("result"):
                    return int(block_data["result"].get("timeStamp", 0)), deployer

    return None, None


KNOWN_CEX_HOT_WALLETS = set(KNOWN_CEX_ADDRESSES)


def get_first_tx_timestamp_multichain(address):
    """Get the EARLIEST first activity across ALL supported chains.
    Internal txs are double-checked when the wallet looks fresh."""
    return get_first_activity_timestamp_multichain(address, API_KEY, verify_age_days=FRESH_AGE_DAYS)


def has_cex_interaction(address):
    """Return a structured anti-CEX decision for Fresh Wallet screening.
    Scans all supported chains so recycling via L2s/BSC is not missed."""
    return analyze_cex_interactions(
        address, KNOWN_CEX_HOT_WALLETS, ZRO_CONTRACT, API_KEY,
        max_per_chain=80, chains=SUPPORTED_CHAINS,
    )


def get_zro_balance(address):
    """Current ZRO balance on Ethereum, or None on API failure."""
    url = (
        f"https://api.etherscan.io/v2/api?chainid=1"
        f"&module=account&action=tokenbalance"
        f"&contractaddress={ZRO_CONTRACT}"
        f"&address={address}&tag=latest"
        f"&apikey={API_KEY}"
    )
    data = fetch_json(url)
    if data and data.get("status") == "1" and data.get("result") is not None:
        try:
            return int(data["result"]) / 1e18
        except (ValueError, TypeError):
            return None
    return None


def has_coinbase_roundtrip(address, cache=None):
    """Check if a wallet has frequent ZRO transfers TO Coinbase hot wallets or CB Prime.
    If a wallet sends ZRO back to Coinbase addresses frequently, it's an internal wallet,
    not an actual investor. Results are cached in fresh_cache to avoid redundant API calls."""
    # Check cache first
    if cache is not None:
        cached = cache.get(address, {})
        if "cb_roundtrip" in cached:
            return cached["cb_roundtrip"]

    url = (
        f"https://api.etherscan.io/v2/api?chainid=1"
        f"&module=account&action=tokentx"
        f"&address={address}"
        f"&contractaddress={ZRO_CONTRACT}"
        f"&startblock=0&endblock=99999999"
        f"&page=1&offset=200&sort=desc"
        f"&apikey={API_KEY}"
    )
    data = fetch_json(url)
    if not data or data.get("status") != "1" or not data.get("result"):
        # Unknown — API failed; caller must NOT label based on this
        return None

    cb_transfers = 0
    total_out = 0
    total_in = 0
    large_out_count = 0  # transfers OUT > 10K ZRO
    for tx in data["result"]:
        from_addr = tx.get("from", "").lower()
        to_addr = tx.get("to", "").lower()
        value = int(tx.get("value", "0")) / 1e18

        if from_addr == address.lower():
            total_out += 1
            if value >= 10_000:
                large_out_count += 1
            if to_addr in KNOWN_COINBASE_WALLETS:
                cb_transfers += 1
        elif to_addr == address.lower():
            total_in += 1
            if from_addr in (KNOWN_COINBASE_WALLETS - COINBASE_PRIME_HUBS):
                cb_transfers += 1

    total_tx = len(data["result"])

    # Heuristic 1: sends TO known Coinbase wallets (original check)
    is_roundtrip = cb_transfers >= 3

    # Heuristic 2: CB Prime internal/operational wallet pattern
    # Very conservative thresholds to avoid filtering real investors:
    # - >100 ZRO transfers = high-volume settlement (investors have <50)
    # - 10+ large OUTs (>10K ZRO) = systematic sweeping
    # - 15+ total OUTs = not just occasional sends to other investors
    # Example: 0x63be has 231 tx, 100+ large OUTs → operational ✅
    # Example: 0x02546e has 2x deposits → investor, NOT filtered ✅
    is_operational = (total_tx >= 100 and large_out_count >= 10 and total_out >= 15)

    result = is_roundtrip or is_operational

    if result and not is_roundtrip:
        print(f"  ⛔ Filtered (operational pattern: {total_tx} tx, {large_out_count} large OUT): {address[:14]}...")

    # Save to cache
    if cache is not None:
        if address not in cache:
            cache[address] = {}
        cache[address]["cb_roundtrip"] = result

    return result


def detect_coinbase_prime(data, cache=None):
    """Auto-detect wallets funded by Coinbase Prime custody hubs.
    Scans outgoing ZRO transfers from known CB Prime addresses,
    labels recipients with 100K+ balance as 'Coinbase Prime Investor'.

    Filters out internal Coinbase wallets that shuttle funds between
    Coinbase hot wallets and CB Prime (detected via round-trip transfers)."""
    print("🏦 Coinbase Prime Investor Detection")

    existing_cb = {h["address"].lower() for h in data["top_holders"]
                   if h.get("label") == "Coinbase Prime Investor"}
    balance_map = {h["address"].lower(): sum(h.get("balances", {}).values())
                   for h in data["top_holders"]}

    # Scan outgoing ZRO transfers from each CB Prime hub
    all_recipients = {}  # addr -> {total, first_ts, last_ts}
    for hub in COINBASE_PRIME_HUBS:
        page = 1
        while True:
            url = (
                f"https://api.etherscan.io/v2/api?chainid=1"
                f"&module=account&action=tokentx"
                f"&address={hub}"
                f"&contractaddress={ZRO_CONTRACT}"
                f"&startblock=0&endblock=99999999"
                f"&page={page}&offset=100&sort=desc"
                f"&apikey={API_KEY}"
            )
            resp = fetch_json(url)
            if not resp or resp.get("status") != "1" or not resp.get("result"):
                break
            for tx in resp["result"]:
                if tx.get("from", "").lower() == hub:
                    to = tx.get("to", "").lower()
                    val = int(tx.get("value", "0")) / 1e18
                    ts = int(tx.get("timeStamp", "0"))
                    if to not in all_recipients:
                        all_recipients[to] = {"total": 0, "first_ts": ts, "last_ts": ts, "last_amount": val}
                    all_recipients[to]["total"] += val
                    all_recipients[to]["first_ts"] = min(all_recipients[to]["first_ts"], ts)
                    if ts >= all_recipients[to]["last_ts"]:
                        all_recipients[to]["last_ts"] = ts
                        all_recipients[to]["last_amount"] = val
            if len(resp["result"]) < 100:
                break
            page += 1
            time.sleep(0.25)

    print(f"   Outgoing transfers to {len(all_recipients)} unique recipients")

    # Update timestamps for ALL existing CB Prime wallets (labeled or cb_funded)
    cb_updated = 0
    for h in data["top_holders"]:
        addr = h["address"].lower()
        info = all_recipients.get(addr)
        if info and (h.get("label") == "Coinbase Prime Investor" or h.get("cb_funded")):
            h["cb_first_funded"] = info["first_ts"]
            h["cb_last_funded"] = info["last_ts"]
            h["cb_total_received"] = round(info["total"])
            h["cb_last_flow_amount"] = round(info.get("last_amount", 0))
            cb_updated += 1
    print(f"   Updated metadata for {cb_updated} existing CB Prime wallets")

    new_labeled = 0
    relabeled = 0
    preserved_fresh = 0
    new_cb_wallets = []  # For Discord alerts
    for h in data["top_holders"]:
        addr = h["address"].lower()
        info = all_recipients.get(addr)
        if not info or info["total"] < CB_MIN_RECEIVED:
            continue
        balance = balance_map.get(addr, 0)
        if balance < CB_MIN_BALANCE:
            continue
        if addr in existing_cb:
            continue  # Already labeled
        # Skip manually excluded internal Coinbase wallets
        if addr in COINBASE_INTERNAL_EXCLUDE:
            print(f"  ⛔ Excluded (internal): {addr[:14]}...")
            continue
        if is_fresh_wallet(h):
            apply_fresh_wallet_label(h, h.get("wallet_created"))
            h["cb_first_funded"] = info["first_ts"]
            h["cb_last_funded"] = info["last_ts"]
            h["cb_total_received"] = round(info["total"])
            h["cb_last_flow_amount"] = round(info.get("last_amount", 0))
            preserved_fresh += 1
            print(f"  🔒 Preserve Fresh: {addr[:14]}... ({balance:,.0f} ZRO)")
            continue
        # Wallets with other labels (BitGo, Token Millionaire, etc.): keep their
        # label but flag them as CB-funded so the CB Prime view includes them.
        existing_label = h.get("label", "")
        existing_type = h.get("type", "")
        if existing_label and existing_type not in ("FRESH", ""):
            if addr not in COINBASE_INTERNAL_EXCLUDE and not h.get("cb_funded"):
                h["cb_funded"] = True
                h["cb_first_funded"] = info["first_ts"]
                h["cb_last_funded"] = info["last_ts"]
                h["cb_total_received"] = round(info["total"])
                h["cb_last_flow_amount"] = round(info.get("last_amount", 0))
                cb_updated += 1
                print(f"  🏷️ CB-funded (label kept: {existing_label}): {addr[:14]}... received {info['total']:,.0f}")
            continue
        # Auto-filter: skip if wallet has frequent round-trip transfers with Coinbase
        time.sleep(0.25)
        roundtrip = has_coinbase_roundtrip(addr, cache)
        if roundtrip is None:
            print(f"  ⚠️ Roundtrip check failed (API): {addr[:14]}... — skipping this run")
            continue
        if roundtrip:
            print(f"  ⛔ Filtered (CB roundtrip): {addr[:14]}... ({balance:,.0f} ZRO)")
            continue
        old_label = existing_label or "(none)"
        h["label"] = "Coinbase Prime Investor"
        h["type"] = "INST"
        h["cb_first_funded"] = info["first_ts"]
        h["cb_last_funded"] = info["last_ts"]
        h["cb_total_received"] = round(info["total"])
        h["cb_last_flow_amount"] = round(info.get("last_amount", 0))
        if old_label == "Fresh Wallet":
            relabeled += 1
            print(f"  🔄 Relabeled: {addr[:14]}... {old_label} → CB Prime ({balance:,.0f} ZRO)")
        else:
            new_labeled += 1
            print(f"  🆕 CB Prime:  {addr[:14]}... ({balance:,.0f} ZRO, received {info['total']:,.0f})")
        new_cb_wallets.append({"address": addr, "balance": balance, "type": "CB_PRIME"})

    # Recipients that are NOT tracked holders yet: fetch balance and add them,
    # otherwise hub recipients outside the snapshot stay invisible forever.
    holder_addrs = {h["address"].lower() for h in data["top_holders"]}
    added_external = 0
    for addr, info in all_recipients.items():
        if info["total"] < CB_MIN_RECEIVED or addr in holder_addrs:
            continue
        if (addr in COINBASE_INTERNAL_EXCLUDE or addr in KNOWN_COINBASE_WALLETS
                or addr in KNOWN_CEX_ADDRESSES or addr == ZRO_CONTRACT):
            continue
        skip_meta = (cache or {}).get(addr, {}).get("cb_recipient_skip")
        if skip_meta and (int(time.time()) - skip_meta) < 7 * 86400:
            continue  # re-check balance weekly at most
        balance = get_zro_balance(addr)
        time.sleep(0.25)
        if balance is None:
            continue  # API failed — retry next run
        if balance < CB_MIN_BALANCE:
            if cache is not None:
                cache.setdefault(addr, {})["cb_recipient_skip"] = int(time.time())
            continue
        roundtrip = has_coinbase_roundtrip(addr, cache)
        time.sleep(0.25)
        if roundtrip is None or roundtrip:
            continue
        data["top_holders"].append({
            "address": addr,
            "balances": {"ethereum": round(balance, 2)},
            "label": "Coinbase Prime Investor",
            "type": "INST",
            "cb_first_funded": info["first_ts"],
            "cb_last_funded": info["last_ts"],
            "cb_total_received": round(info["total"]),
            "cb_last_flow_amount": round(info.get("last_amount", 0)),
        })
        added_external += 1
        new_labeled += 1
        new_cb_wallets.append({"address": addr, "balance": balance, "type": "CB_PRIME"})
        print(f"  ➕ CB Prime (added to holders): {addr[:14]}... ({balance:,.0f} ZRO, received {info['total']:,.0f})")
    if added_external:
        print(f"   Added {added_external} previously untracked hub recipients")

    total_cb = sum(1 for h in data["top_holders"] if h.get("label") == "Coinbase Prime Investor")
    print(f"   Total CB Prime wallets: {total_cb} (new: {new_labeled}, relabeled: {relabeled})")

    # Prune cb_prime_transfers to last 1000 entries
    transfers = data.get("cb_prime_transfers", [])
    if len(transfers) > 1000:
        data["cb_prime_transfers"] = transfers[-1000:]
        print(f"   Pruned cb_prime_transfers: {len(transfers)} → 1000")

    print()
    return new_cb_wallets, cb_updated, preserved_fresh


def main():
    if not API_KEY:
        print("❌ ETHERSCAN_API_KEY not set")
        return

    with open(DATA_PATH) as f:
        data = json.load(f)

    # Build label_map for funding source detection
    label_map = {}
    for h in data["top_holders"]:
        lbl = h.get("label", "")
        if lbl:
            label_map[h["address"].lower()] = lbl

    # ── Phase 0: Age out expired NEW_INST and FRESH labels (separate pass,
    # runs over ALL holders — labeled wallets are skipped by the candidate
    # loop, so expiry must happen here) ──
    cache = load_cache()
    now = int(time.time())
    cutoff = now - (FRESH_AGE_DAYS * 86400)
    aged_out = 0
    for h in data["top_holders"]:
        addr = h["address"].lower()
        if h.get("type") == "NEW_INST":
            cached = cache.get(addr, {})
            first_ts = cached.get("first_ts", 0)
            if first_ts and (now - first_ts) > (FRESH_AGE_DAYS * 86400):
                old_label = h.get("label", "")
                h["label"] = ""
                h["type"] = ""
                cache[addr] = {"result": "OLD", "checked": now}
                aged_out += 1
                print(f"  ⏰ Aged out: {addr[:14]}... (was: {old_label})")
        elif h.get("type") == "FRESH" or h.get("fresh") is True:
            # Explicit human labels are exempt; legacy auto labels carried
            # label_manual=True by mistake, so that flag is NOT honored here.
            if h.get("label_source") == "manual":
                continue
            created = h.get("wallet_created") or cache.get(addr, {}).get("first_ts", 0)
            if created and (now - created) > (FRESH_LABEL_TTL_DAYS * 86400):
                age_days = (now - created) // 86400
                for key in FRESH_METADATA_KEYS:
                    h.pop(key, None)
                cache[addr] = {"result": "OLD", "first_ts": created, "checked": now}
                aged_out += 1
                print(f"  ⏰ FRESH expired: {addr[:14]}... (wallet {age_days}d old > TTL {FRESH_LABEL_TTL_DAYS}d)")
    if aged_out:
        print(f"   Expired {aged_out} labels")
    print()

    # Phase 1: Coinbase Prime detection (before fresh wallet scan)
    cb_wallets, cb_updated, preserved_fresh = detect_coinbase_prime(data, cache)

    # Get existing labeled addresses (skip these)
    already_labeled = set()
    for h in data["top_holders"]:
        addr = h["address"].lower()
        if h.get("label"):
            already_labeled.add(addr)

    # Find candidates: >10K ZRO, no existing label
    candidates = []
    for h in data["top_holders"]:
        addr = h["address"].lower()
        if addr in already_labeled:
            continue
        total = sum(h.get("balances", {}).values())
        if total >= MIN_BALANCE_FOR_CHECK:
            candidates.append(h)

    print(f"🔍 Fresh Wallet Detection (improved)")
    print(f"   Already labeled (skip): {len(already_labeled)}")
    print(f"   Candidates to check: {len(candidates)}")
    print(f"   Cutoff date: {time.strftime('%Y-%m-%d', time.gmtime(cutoff))}")
    print()

    if not candidates:
        print("✅ No new candidates to check")
        # Still save data if aging or CB detection changed something
        if aged_out > 0 or len(cb_wallets) > 0 or cb_updated > 0 or preserved_fresh > 0:
            save_cache(cache)
            atomic_json_dump(data, DATA_PATH)
            print(f"💾 Saved changes")
        return

    new_fresh = 0
    new_inst = 0
    skipped_contracts = 0
    checked = 0
    cache_hits = 0
    relabeled = 0
    new_wallets = []  # Collect for Discord alerts

    now_ts = now

    for h in candidates:
        addr = h["address"].lower()
        total = sum(h.get("balances", {}).values())
        checked += 1

        # Check cache first
        cached = cache.get(addr)
        if cached:
            result = cached.get("result")  # OLD, FRESH, NEW_INST, SKIP
            # OLD wallets stay OLD forever
            if result == "OLD":
                cache_hits += 1
                continue
            if result == "FRESH":
                first_ts = cached.get("first_ts", 0)
                # Past TTL: do NOT re-apply the label — flip cache to OLD
                if first_ts and (now_ts - first_ts) > (FRESH_LABEL_TTL_DAYS * 86400):
                    cache[addr] = {"result": "OLD", "first_ts": first_ts, "checked": now_ts}
                    cache_hits += 1
                    continue
                apply_fresh_wallet_label(h, first_ts)
                profile = has_cex_interaction(addr)
                apply_fresh_profile(h, profile)
                # Check funding source + last inflow if label was lost during merge
                if not h.get("funded_by") or not h.get("last_flow"):
                    funder, li_ts, li_amt = get_funding_source(addr, label_map)
                    if funder and not h.get("funded_by"):
                        h["funded_by"] = funder
                        print(f"     💰 Funded by: {funder}")
                    if li_ts and not h.get("last_flow"):
                        h["last_flow"] = li_ts
                        h["last_flow_amount"] = li_amt
                    time.sleep(0.25)
                cache[addr]["checked"] = now_ts
                cache_hits += 1
                continue
            # NEW_INST: re-check if they've aged out (>30 days since first_ts)
            first_ts = cached.get("first_ts", 0)
            if result == "NEW_INST" and first_ts and (now_ts - first_ts) > (FRESH_AGE_DAYS * 86400):
                # Aged out — remove label and mark as OLD
                cache[addr] = {"result": "OLD", "checked": now_ts}
                if h.get("type") == "NEW_INST" and not h.get("label_manual"):
                    h.pop("label", None)
                    h.pop("type", None)
                cache_hits += 1
                continue
            elif result == "NEW_INST":
                # Still fresh — ensure label is applied (may have been lost during merge)
                first_ts = cached.get("first_ts", 0)
                if h.get("type") != "NEW_INST":
                    h["label"] = "New Institutional"
                    h["type"] = "NEW_INST"
                    # Check funding source + last inflow
                    funder, li_ts, li_amt = get_funding_source(addr, label_map)
                    if funder:
                        h["funded_by"] = funder
                        print(f"     💰 Funded by: {funder}")
                    if li_ts:
                        h["last_flow"] = li_ts
                        h["last_flow_amount"] = li_amt
                    time.sleep(0.25)
                    relabeled += 1
                    print(f"  🔄 Re-labeled {addr[:14]}... as NEW_INST (label was missing)")
                # Always ensure wallet_created is set from cache
                if first_ts and not h.get("wallet_created"):
                    h["wallet_created"] = first_ts
                cache_hits += 1
                continue
            # SKIP results: re-check periodically (every 7 days)
            if result == "SKIP" and (now_ts - cached.get("checked", 0)) < 7 * 86400:
                cache_hits += 1
                continue

        try:
            # Step 1: Check if it's a contract on any chain where it holds ZRO
            contract, contract_chain = is_contract(addr, h.get("balances"))
            time.sleep(0.25)

            if contract:
                # For contracts: check creation date and deployer (on the chain with code)
                creation_ts, deployer = get_contract_creation_timestamp(addr, contract_chain or 1)
                time.sleep(0.25)

                if creation_ts and creation_ts > cutoff:
                    wallet_age = (now - creation_ts) // 86400
                    if deployer and deployer in KNOWN_DEPLOYERS:
                        h["label"] = "New Institutional"
                        h["type"] = "NEW_INST"
                        new_inst += 1
                        cache[addr] = {"result": "NEW_INST", "first_ts": creation_ts, "checked": now_ts}
                        new_wallets.append({"address": addr, "balance": total, "age_days": wallet_age, "type": "NEW_INST", "wallet_type": "Contract"})
                        print(f"  🏛️ NEW INST: {addr[:14]}... ({total:,.0f} ZRO, contract {wallet_age}d old, deployer: {deployer[:10]}...)")
                    else:
                        apply_fresh_wallet_label(h, creation_ts)
                        apply_fresh_profile(h, {
                            "profile": "new_contract",
                            "profile_label": "New contract",
                            "reason": "fresh_contract",
                            "score": 0,
                            "incoming_from_cex_count": 0,
                            "outgoing_to_cex_count": 0,
                            "total_cex_touch_count": 0,
                            "incoming_from_cex_value": 0,
                            "outgoing_to_cex_value": 0,
                        })
                        funder, li_ts, li_amt = get_funding_source(addr, label_map)
                        if funder:
                            h["funded_by"] = funder
                        if li_ts:
                            h["last_flow"] = li_ts
                            h["last_flow_amount"] = li_amt
                        time.sleep(0.25)
                        new_fresh += 1
                        cache[addr] = {"result": "FRESH", "first_ts": creation_ts, "checked": now_ts}
                        new_wallets.append({
                            "address": addr,
                            "balance": total,
                            "age_days": wallet_age,
                            "type": "FRESH",
                            "wallet_type": "Contract",
                            "funded_by": funder or "",
                            "fresh_profile": h.get("fresh_profile_label", ""),
                            "fresh_signal": h.get("fresh_signal_label", ""),
                        })
                        print(f"  🟢 FRESH: {addr[:14]}... ({total:,.0f} ZRO, contract {wallet_age}d old{', via '+funder if funder else ''})")
                elif deployer and deployer in KNOWN_DEPLOYERS:
                    wallet_age = (now - creation_ts) // 86400 if creation_ts else 0
                    skipped_contracts += 1
                    cache[addr] = {"result": "OLD", "checked": now_ts}
                    print(f"  🏛️ OLD INST: {addr[:14]}... ({total:,.0f} ZRO, contract {wallet_age}d old)")
                elif creation_ts:
                    wallet_age = (now - creation_ts) // 86400
                    cache[addr] = {"result": "OLD", "checked": now_ts}
                    print(f"  ⚪ OLD:   {addr[:14]}... ({total:,.0f} ZRO, contract {wallet_age}d old)")
                else:
                    cache[addr] = {"result": "SKIP", "checked": now_ts}
                    print(f"  ❓ SKIP:  {addr[:14]}... ({total:,.0f} ZRO, contract, no creation data)")
            else:
                # For EOAs: check first transaction across ALL chains
                first_ts = get_first_tx_timestamp_multichain(addr)

                if first_ts and first_ts > cutoff:
                    wallet_age = (now - first_ts) // 86400
                    # Check for CEX deposit pattern before labeling
                    time.sleep(0.25)
                    cex_filter = has_cex_interaction(addr)
                    if cex_filter["profile"] == "cex_recycler":
                        cache[addr] = {
                            "result": "OLD",
                            "first_ts": first_ts,
                            "checked": now_ts,
                            "reason": cex_filter["reason"],
                        }
                        print(
                            f"  🏦 CEX:   {addr[:14]}... ({total:,.0f} ZRO, EOA {wallet_age}d old, "
                            f"profile={cex_filter['profile']}, out_to_cex={cex_filter['outgoing_to_cex_count']})"
                        )
                    else:
                        apply_fresh_wallet_label(h, first_ts)
                        apply_fresh_profile(h, cex_filter)
                        funder, li_ts, li_amt = get_funding_source(addr, label_map)
                        if funder:
                            h["funded_by"] = funder
                        if li_ts:
                            h["last_flow"] = li_ts
                            h["last_flow_amount"] = li_amt
                        time.sleep(0.25)
                        new_fresh += 1
                        cache[addr] = {"result": "FRESH", "first_ts": first_ts, "checked": now_ts}
                        new_wallets.append({
                            "address": addr,
                            "balance": total,
                            "age_days": wallet_age,
                            "type": "FRESH",
                            "wallet_type": "EOA",
                            "funded_by": funder or "",
                            "fresh_profile": h.get("fresh_profile_label", ""),
                            "fresh_signal": h.get("fresh_signal_label", ""),
                        })
                        print(
                            f"  🟢 FRESH: {addr[:14]}... ({total:,.0f} ZRO, EOA {wallet_age}d old"
                            f"{', via '+funder if funder else ''}, profile={h.get('fresh_profile', 'independent')})"
                        )
                elif first_ts:
                    wallet_age = (now - first_ts) // 86400
                    cache[addr] = {"result": "OLD", "first_ts": first_ts, "checked": now_ts}
                    print(f"  ⚪ OLD:   {addr[:14]}... ({total:,.0f} ZRO, EOA {wallet_age}d old, multi-chain)")
                else:
                    cache[addr] = {"result": "SKIP", "checked": now_ts}
                    print(f"  ❓ SKIP:  {addr[:14]}... ({total:,.0f} ZRO, no TX found)")
        except Exception as e:
            print(f"  ⚠️ ERROR: {addr[:14]}... — {type(e).__name__}")
            time.sleep(2)  # Back off on errors

        # Progress
        if checked % 50 == 0:
            print(f"   ... checked {checked}/{len(candidates)}")

    print()
    print(f"✅ Done!")
    print(f"   Cache hits (skipped): {cache_hits}")
    print(f"   API-checked: {checked - cache_hits}")
    print(f"   New FRESH wallets: {new_fresh}")
    print(f"   New INSTITUTIONAL wallets: {new_inst}")
    print(f"   Old institutional contracts: {skipped_contracts}")

    # Always save cache (even if no fresh wallets found)
    save_cache(cache)
    print(f"💾 Cache saved ({len(cache)} entries)")

    has_changes = (
        new_fresh > 0
        or new_inst > 0
        or len(cb_wallets) > 0
        or cb_updated > 0
        or preserved_fresh > 0
        or aged_out > 0
        or relabeled > 0
    )
    if has_changes:
        atomic_json_dump(data, DATA_PATH)
        print(f"💾 Saved to {DATA_PATH}")

        # Send Discord alerts for new wallets
        if new_wallets:
            send_discord_alerts(new_wallets)
    else:
        print("   No changes needed")


def get_zro_price():
    """Fetch current ZRO price from CoinGecko (best-effort)."""
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=layerzero&vs_currencies=usd"
        data = fetch_json(url)
        if data and "layerzero" in data:
            return data["layerzero"]["usd"]
    except Exception:
        pass
    return None


def send_discord_alerts(wallets):
    """Send rich embed notifications to Discord via webhook."""
    if not DISCORD_WEBHOOK_URL:
        print("⚠️ DISCORD_WEBHOOK_URL not set — skipping Discord alerts")
        return

    price = get_zro_price()
    print(f"📢 Sending {len(wallets)} Discord alert(s)...")

    for w in wallets:
        addr = w["address"]
        short_addr = addr[:6] + "…" + addr[-4:]
        balance = w["balance"]
        usd_val = f" (${balance * price:,.0f})" if price else ""
        is_inst = w["type"] == "NEW_INST"

        # Green for FRESH, Blue for NEW_INST
        color = 0x3B82F6 if is_inst else 0x34D399
        title = "🏛️ New Institutional Wallet" if is_inst else "🟢 New Fresh Wallet Detected"

        etherscan_url = f"https://etherscan.io/address/{addr}"
        debank_url = f"https://debank.com/profile/{addr}"

        fields = [
                {"name": "Address", "value": f"[`{short_addr}`]({etherscan_url})", "inline": True},
                {"name": "Balance", "value": f"**{balance:,.0f} ZRO**{usd_val}", "inline": True},
                {"name": "Age", "value": f"{w['age_days']} days", "inline": True},
                {"name": "Type", "value": w["wallet_type"], "inline": True},
            ]
        if w.get("fresh_profile"):
            fields.append({"name": "Profile", "value": w["fresh_profile"], "inline": True})
        if w.get("fresh_signal") and w["fresh_signal"] != "Fresh wallet":
            fields.append({"name": "Signal", "value": w["fresh_signal"], "inline": True})
        if w.get("funded_by"):
            fields.append({"name": "💰 Funded by", "value": f"**{w['funded_by']}**", "inline": True})
        fields.append({"name": "Links", "value": f"[Etherscan]({etherscan_url}) · [DeBank]({debank_url})", "inline": False})

        embed = {
            "title": title,
            "color": color,
            "fields": fields,
            "footer": {"text": "ZRO Fresh Wallet Alert"},
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

        payload = json.dumps({"embeds": [embed]}).encode("utf-8")
        try:
            req = Request(DISCORD_WEBHOOK_URL, data=payload, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", "ZRO-Dashboard/1.0")
            with urlopen(req, timeout=10) as resp:
                if resp.status in (200, 204):
                    print(f"  ✅ Alert sent: {short_addr}")
                else:
                    print(f"  ⚠️ Webhook returned {resp.status}")
        except Exception as e:
            print(f"  ❌ Webhook error: {type(e).__name__}")
        time.sleep(1)  # Rate limit: 1 per second

    # Summary embed
    total_balance = sum(w["balance"] for w in wallets)
    total_usd = f" (${total_balance * price:,.0f})" if price else ""
    fresh_count = sum(1 for w in wallets if w["type"] == "FRESH")
    inst_count = sum(1 for w in wallets if w["type"] == "NEW_INST")

    parts = []
    if fresh_count:
        parts.append(f"**{fresh_count}** fresh")
    if inst_count:
        parts.append(f"**{inst_count}** institutional")

    summary_embed = {
        "title": "📊 Fresh Wallet Scan Complete",
        "description": f"Found {' + '.join(parts)} wallet(s)\nTotal: **{total_balance:,.0f} ZRO**{total_usd}",
        "color": 0xA855F7,
        "footer": {"text": "ZRO Analytics · Daily Scan"},
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    try:
        payload = json.dumps({"embeds": [summary_embed]}).encode("utf-8")
        req = Request(DISCORD_WEBHOOK_URL, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "ZRO-Dashboard/1.0")
        with urlopen(req, timeout=10):
            print("  ✅ Summary alert sent")
    except Exception as e:
        print(f"  ❌ Summary webhook error: {type(e).__name__}")


if __name__ == "__main__":
    main()
