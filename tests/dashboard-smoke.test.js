const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const rootDir = path.resolve(__dirname, '..');
const indexHtml = fs.readFileSync(path.join(rootDir, 'index.html'), 'utf8');
const appJs = fs.readFileSync(path.join(rootDir, 'app.js'), 'utf8');
const styleCss = fs.readFileSync(path.join(rootDir, 'style.css'), 'utf8');
const dashboardData = JSON.parse(fs.readFileSync(path.join(rootDir, 'zro_data.json'), 'utf8'));
const holdersMultichain = JSON.parse(fs.readFileSync(path.join(rootDir, 'holders_multichain.json'), 'utf8'));
const packageJson = JSON.parse(fs.readFileSync(path.join(rootDir, 'package.json'), 'utf8'));
const refreshEntrypoint = fs.readFileSync(path.join(rootDir, 'refresh_dashboard_data.py'), 'utf8');
const sanitizeEntrypoint = fs.readFileSync(path.join(rootDir, 'sanitize_zro_data.py'), 'utf8');
const generateFlowsEntrypoint = fs.readFileSync(path.join(rootDir, 'generate_flows.py'), 'utf8');
const updateDataEntrypoint = fs.readFileSync(path.join(rootDir, 'update_data.py'), 'utf8');
const detectFreshEntrypoint = fs.readFileSync(path.join(rootDir, 'detect_fresh.py'), 'utf8');
const backfillFreshEntrypoint = fs.readFileSync(path.join(rootDir, 'backfill_fresh.py'), 'utf8');
const freshWalletHelpers = fs.readFileSync(path.join(rootDir, 'fresh_wallet_utils.py'), 'utf8');
const cexRegistry = fs.readFileSync(path.join(rootDir, 'cex_addresses.py'), 'utf8');
const autoLabelEntrypoint = fs.readFileSync(path.join(rootDir, 'auto_label.py'), 'utf8');
const cbMonitorEntrypoint = fs.readFileSync(path.join(rootDir, 'monitor_cb_prime.py'), 'utf8');
const whaleMonitorEntrypoint = fs.readFileSync(path.join(rootDir, 'monitor_whale_transfers.py'), 'utf8');
const verifyPalaceEntrypoint = fs.readFileSync(path.join(rootDir, 'verify_palace_rules.py'), 'utf8');
const hourlyWorkflow = fs.readFileSync(path.join(rootDir, '.github/workflows/hourly-monitor.yml'), 'utf8');
const fullWorkflow = fs.readFileSync(path.join(rootDir, '.github/workflows/update-data.yml'), 'utf8');

function extractIds(html) {
  const ids = [];
  const pattern = /\bid="([^"]+)"/g;
  for (const match of html.matchAll(pattern)) ids.push(match[1]);
  return ids;
}

test('dashboard markup and scripts do not rely on inline event handlers', () => {
  const inlineHandlerPattern = /\son(?:click|input|change|keydown|error)=/i;
  assert.doesNotMatch(indexHtml, inlineHandlerPattern);
  assert.doesNotMatch(appJs, inlineHandlerPattern);
});

test('index.html keeps IDs unique', () => {
  const ids = extractIds(indexHtml);
  const duplicates = ids.filter((id, index) => ids.indexOf(id) !== index);
  assert.deepEqual(duplicates, []);
});

test('app.js includes URL state helpers and delegated interaction plumbing', () => {
  assert.match(appJs, /activeTab\s*=\s*'overview'/);
  assert.match(appJs, /stateSyncReady\s*=\s*false/);
  assert.match(appJs, /requestHistoryMode/);
  assert.match(appJs, /function applyStateFromUrl\(/);
  assert.match(appJs, /function updateUrlState\(/);
  assert.match(appJs, /function syncControlsFromState\(/);
  assert.match(appJs, /function initEventDelegation\(/);
  assert.match(appJs, /window\.addEventListener\('popstate', handlePopState\)/);
  assert.match(appJs, /data-page-target/);
  assert.match(appJs, /function compareFreshSignal\(/);
  assert.match(appJs, /function getFreshCreatedDisplay\(/);
  assert.match(appJs, /function getSnapshotStatusMeta\(/);
  assert.match(appJs, /function renderHeaderStatus\(/);
  assert.match(appJs, /function setFreshFilter\(/);
  assert.match(appJs, /function setActiveDataChoice\(/);
  assert.match(appJs, /function getFreshWalletUniverse\(/);
  assert.match(appJs, /data-fresh-filter-target/);
});

test('repo exposes one-command local refresh entrypoints', () => {
  assert.equal(packageJson.scripts['refresh:data'], 'python3 refresh_dashboard_data.py --mode full');
  assert.equal(packageJson.scripts['refresh:data:hourly'], 'python3 refresh_dashboard_data.py --mode hourly');
  assert.equal(packageJson.scripts['refresh:data:plan'], 'python3 refresh_dashboard_data.py --mode full --dry-run');
  assert.match(refreshEntrypoint, /PIPELINES =/);
  assert.match(refreshEntrypoint, /"full":/);
  assert.match(refreshEntrypoint, /"hourly":/);
  assert.match(refreshEntrypoint, /Backfill fresh wallet metadata/);
  assert.match(refreshEntrypoint, /Normalize zro_data\.json/);
  assert.match(refreshEntrypoint, /--dry-run/);
  assert.match(sanitizeEntrypoint, /duplicate_holder_records_removed/);
  assert.match(sanitizeEntrypoint, /chain_balance_anomalies/);
  assert.match(updateDataEntrypoint, /sync_chain_snapshot_supply/);
  assert.match(updateDataEntrypoint, /sync_holders_multichain_metadata/);
  assert.match(updateDataEntrypoint, /supply_source/);
  assert.match(updateDataEntrypoint, /indexed_holder_snapshot/);
});

test('flow generation keeps chain context and focuses rankings on tracked holders', () => {
  assert.match(generateFlowsEntrypoint, /"chain": chain_name/);
  assert.match(generateFlowsEntrypoint, /FLOW_INFRA_TYPES/);
  assert.match(generateFlowsEntrypoint, /FLOW_COHORT_LABELS/);
  assert.match(generateFlowsEntrypoint, /ACCUMULATION_SOURCE_LABELS/);
  assert.match(generateFlowsEntrypoint, /SELLER_PROFILE_LABELS/);
  assert.match(generateFlowsEntrypoint, /FRESH_FLOW_LABELS/);
  assert.match(generateFlowsEntrypoint, /retention_ratio/);
  assert.match(generateFlowsEntrypoint, /primary_flow_chain/);
  assert.match(generateFlowsEntrypoint, /chain_unresolved/);
  assert.match(generateFlowsEntrypoint, /FLOW_MIN_NET_RETENTION/);
  assert.match(generateFlowsEntrypoint, /FLOW_MIN_SELL_BALANCE_SHARE/);
  assert.match(generateFlowsEntrypoint, /derive_flow_cohort/);
  assert.match(generateFlowsEntrypoint, /derive_accumulation_source/);
  assert.match(generateFlowsEntrypoint, /derive_seller_profile/);
  assert.match(generateFlowsEntrypoint, /derive_fresh_flow_signal/);
  assert.match(generateFlowsEntrypoint, /derive_sell_pressure_score/);
  assert.match(generateFlowsEntrypoint, /derive_flow_score/);
  assert.match(generateFlowsEntrypoint, /is_meaningful_accumulator/);
  assert.match(generateFlowsEntrypoint, /is_meaningful_seller/);
  assert.match(sanitizeEntrypoint, /def normalize_flows\(/);
  assert.match(sanitizeEntrypoint, /chain_unresolved_rows/);
  assert.match(sanitizeEntrypoint, /flow_cohort_label/);
  assert.match(sanitizeEntrypoint, /accumulation_source_label/);
  assert.match(sanitizeEntrypoint, /seller_profile_label/);
  assert.match(sanitizeEntrypoint, /fresh_flow_label/);
  assert.match(sanitizeEntrypoint, /sell_pressure_score/);
  assert.match(sanitizeEntrypoint, /flow_score/);
  assert.match(sanitizeEntrypoint, /excluded_low_signal/);
  assert.match(sanitizeEntrypoint, /excluded_low_retention/);
  assert.match(appJs, /function hydrateFlowChainFallbacks\(/);
  assert.match(appJs, /function getHolderFlowChainFallbacks\(/);
  assert.match(appJs, /function flowMatchesChain\(/);
  assert.match(appJs, /function isMeaningfulFlowItem\(/);
  assert.match(appJs, /function getFlowCohort\(/);
  assert.match(appJs, /function getFlowAccumulationSource\(/);
  assert.match(appJs, /function getFreshFlowSignal\(/);
  assert.match(appJs, /function getSellerProfile\(/);
  assert.match(appJs, /function getSellPressureScore\(/);
  assert.match(appJs, /function getFlowDisplayScore\(/);
  assert.match(appJs, /function getFlowSignalMeta\(/);
  assert.match(appJs, /function getFlowIntensityPct\(/);
  assert.match(appJs, /function buildFlowDetailPayload\(/);
  assert.match(appJs, /function flowMatchesCohort\(/);
  assert.match(appJs, /FLOW_MIN_NET_RETENTION/);
  assert.match(appJs, /chain_unresolved_rows/);
  assert.match(indexHtml, /data-flow-cohort="organic"/);
  assert.match(indexHtml, /data-flow-cohort="strategic"/);
  assert.match(indexHtml, /data-flow-cohort="coinbase"/);
  assert.match(indexHtml, /id="flow-context-note"/);
  assert.match(indexHtml, /id="flow-signal-strip"/);
  assert.match(indexHtml, /id="acc-meta"/);
  assert.match(indexHtml, /id="sell-meta"/);
  assert.match(indexHtml, /<col style="width:52px"><col style="width:60%"><col style="width:40%">/);
  assert.match(styleCss, /flow-context-note/);
  assert.match(styleCss, /flow-signal-strip/);
  assert.match(styleCss, /flow-col-meta/);
  assert.match(styleCss, /flow-col-title-wrap/);
  assert.match(styleCss, /flow-signal-badge/);
  assert.match(styleCss, /flow-intensity-bar/);
  assert.match(styleCss, /flow-wallet-stack/);
  assert.match(styleCss, /flow-signal-stack/);
  assert.match(styleCss, /@media\(max-width:1180px\)/);
  assert.match(styleCss, /#whale-table\s*\{\s*min-width:960px;/);
  assert.doesNotMatch(styleCss, /#flow-card \.data-table\.table-mobile-flow,\s*#whale-table/);
  assert.match(styleCss, /h-badge-flow-cohort/);
  assert.match(styleCss, /h-badge-flow-source/);
  assert.match(styleCss, /h-badge-flow-fresh/);
  assert.match(styleCss, /h-badge-flow-profile/);
  assert.match(styleCss, /h-flow-meta/);
  assert.match(indexHtml, /Tracked holders only/);
});

test('fresh wallet labels survive merges but expire after the TTL', () => {
  assert.match(updateDataEntrypoint, /label_source/);
  assert.match(updateDataEntrypoint, /fresh/);
  assert.match(detectFreshEntrypoint, /def apply_fresh_wallet_label\(/);
  assert.match(detectFreshEntrypoint, /FRESH_LABEL_TTL_DAYS/);
  assert.match(detectFreshEntrypoint, /FRESH expired/);
  assert.match(detectFreshEntrypoint, /Preserve Fresh/);
  assert.match(whaleMonitorEntrypoint, /"label_source": "auto_fresh"/);
});

test('fresh wallet heuristics use shared multi-chain helpers', () => {
  assert.match(freshWalletHelpers, /SUPPORTED_CHAINS/);
  assert.match(freshWalletHelpers, /PRIMARY_CEX_CHAINS/);
  assert.match(freshWalletHelpers, /def get_first_activity_timestamp_multichain/);
  assert.match(freshWalletHelpers, /def get_latest_zro_transfer_context_multichain/);
  assert.match(freshWalletHelpers, /def analyze_cex_interactions/);
  assert.match(freshWalletHelpers, /def derive_fresh_signal/);
  assert.match(freshWalletHelpers, /def has_cex_interaction_multichain/);
  assert.match(detectFreshEntrypoint, /from fresh_wallet_utils import/);
  assert.match(backfillFreshEntrypoint, /from fresh_wallet_utils import/);
  assert.match(whaleMonitorEntrypoint, /from fresh_wallet_utils import/);
  assert.doesNotMatch(detectFreshEntrypoint, /return None, deployer/);
});

test('whale transfer pipeline keeps canonical CEX labels and event identity', () => {
  assert.match(whaleMonitorEntrypoint, /def get_transfer_event_id\(/);
  assert.match(whaleMonitorEntrypoint, /def mark_seen\(/);
  assert.match(whaleMonitorEntrypoint, /logIndex/);
  assert.match(whaleMonitorEntrypoint, /event_id/);
  assert.match(whaleMonitorEntrypoint, /Skip internal CEX-to-CEX transfers/);
  assert.match(sanitizeEntrypoint, /def normalize_whale_transfers\(/);
  assert.match(sanitizeEntrypoint, /removed_cex_to_cex/);
  assert.match(sanitizeEntrypoint, /deduplicated_rows/);
  assert.match(sanitizeEntrypoint, /whale_transfer_diagnostics/);
  assert.match(appJs, /Known CEX addresses \(must remain canonical\)/);
  assert.match(appJs, /indexed Ethereum feed/);
});

test('whale transfers expose premium discovery controls and scoring cues', () => {
  assert.match(indexHtml, /id="whale-filter-pills"/);
  assert.match(indexHtml, /data-whale-filter="ALL"/);
  assert.match(indexHtml, /data-whale-filter="BUY"/);
  assert.match(indexHtml, /data-whale-filter="SELL"/);
  assert.match(indexHtml, /data-whale-filter="MOVE"/);
  assert.match(indexHtml, /id="whale-count"/);
  assert.match(indexHtml, /id="whale-signal-strip"/);
  assert.match(appJs, /const WHALE_FILTER_LABELS =/);
  assert.match(appJs, /let whaleFilter = 'ALL'/);
  assert.match(appJs, /function getWhaleFilterKey\(/);
  assert.match(appJs, /function whaleMatchesFilter\(/);
  assert.match(appJs, /function setWhaleFilter\(/);
  assert.match(appJs, /function getWhaleContextMeta\(/);
  assert.match(appJs, /function getWhaleScoreMeta\(/);
  assert.match(appJs, /function buildWhaleDetailPayload\(/);
  assert.match(appJs, /whale-score-badge/);
  assert.match(appJs, /whale-context-badge/);
  assert.match(appJs, /whaleFilter !== 'ALL'/);
  assert.match(styleCss, /\.whale-filter-pills button/);
  assert.match(styleCss, /\.whale-signal-strip/);
  assert.match(styleCss, /\.whale-score-badge/);
  assert.match(styleCss, /\.whale-context-badge/);
  assert.match(styleCss, /\.whale-score-row-prime/);
  assert.match(styleCss, /overflow-wrap:anywhere/);
});

test('CEX registry and anti-CEX heuristics are centralized and refined', () => {
  assert.match(cexRegistry, /KNOWN_CEX_ADDRESSES =/);
  assert.match(cexRegistry, /KNOWN_COINBASE_ADDRESSES =/);
  assert.match(autoLabelEntrypoint, /from cex_addresses import KNOWN_CEX_ADDRESSES/);
  assert.match(updateDataEntrypoint, /from cex_addresses import KNOWN_CEX_ADDRESSES/);
  assert.match(backfillFreshEntrypoint, /from cex_addresses import KNOWN_CEX_ADDRESSES/);
  assert.match(whaleMonitorEntrypoint, /from cex_addresses import KNOWN_CEX_ADDRESSES/);
  assert.match(cbMonitorEntrypoint, /from cex_addresses import KNOWN_CEX_ADDRESSES/);
  assert.match(freshWalletHelpers, /def apply_fresh_profile/);
  assert.match(freshWalletHelpers, /profile = "cex_recycler"/);
  assert.match(freshWalletHelpers, /profile = "active_cex_user"/);
  assert.match(freshWalletHelpers, /profile = "mixed_cex_activity"/);
  assert.match(freshWalletHelpers, /profile = "cex_accumulator"/);
  assert.match(freshWalletHelpers, /profile = "cex_funded"/);
  assert.match(freshWalletHelpers, /outgoing_to_cex_count >= 20/);
  assert.match(freshWalletHelpers, /signal = "fresh_whale_accumulator"/);
  assert.match(freshWalletHelpers, /signal = "fresh_accumulator"/);
  assert.match(freshWalletHelpers, /signal = "accumulator_watchlist"/);
  assert.match(freshWalletHelpers, /signal = "high_turnover"/);
  assert.match(detectFreshEntrypoint, /if cex_filter\["profile"\] == "cex_recycler":/);
  assert.match(updateDataEntrypoint, /fresh_signal_label/);
  assert.match(sanitizeEntrypoint, /fresh_signal_label/);
  assert.match(appJs, /fresh_profile_label/);
  assert.match(appJs, /fresh_signal_label/);
  assert.doesNotMatch(freshWalletHelpers, /return has_deposit or cex_interactions >= 2/);
  assert.doesNotMatch(freshWalletHelpers, /multiple_cex_deposits/);
});

test('CEX trend ends with the indexed feed rather than filling later dates with zeros', () => {
  const chart = {};
  const context = { document: { addEventListener() {}, getElementById() { return chart; } } };
  const vm = require('node:vm');
  vm.runInNewContext(appJs, context);
  vm.runInNewContext('DATA = {meta: {}, whale_transfers: []}; renderNetFlowTrend()', context);
  assert.match(chart.textContent, /No indexed whale transfers/);
  vm.runInNewContext(`DATA.whale_transfers = [
    { timestamp: Date.UTC(2026, 11, 3) / 1000, type: 'CEX_DEPOSIT', value: 100000 },
    { timestamp: Date.UTC(2026, 11, 1) / 1000, type: 'TRANSFER', value: 200000 }
  ]; renderNetFlowTrend()`, context);
  assert.match(chart.innerHTML, /3 Dec 2026/);
  assert.match(chart.innerHTML, /03\.12: -100/);
  assert.doesNotMatch(chart.innerHTML, /04\.12:/);
});

test('only transfers contributing to net flow have directional signs', () => {
  const context = { document: { addEventListener() {} } };
  require('node:vm').runInNewContext(appJs, context);
  for (const type of ['BUY', 'INFLOW', 'CEX_WITHDRAWAL']) assert.equal(context.transferSign(type), '+');
  for (const type of ['SELL', 'OUTFLOW', 'CEX_DEPOSIT']) assert.equal(context.transferSign(type), '-');
  for (const type of ['TRANSFER', 'INTERNAL', 'DISTRIBUTION', 'UNKNOWN']) assert.equal(context.transferSign(type), '');
  assert.equal(context.latestTransferLabel([]), '');
  assert.equal(context.latestTransferLabel([{timestamp: 2}, {timestamp: 1}]), context.latestTransferLabel([{timestamp: 2}]));
});

test('wallet links and charts do not depend on blocked assets or invalid SVG dimensions', () => {
  assert.match(appJs, /aria-label="Open in DeBank"/);
  assert.doesNotMatch(appJs, /debank\.com\/favicon|<svg[^>]*height="auto"/);
});

test('typed wallet searches stay out of shared URLs while filters remain shareable', () => {
  const context = {
    URLSearchParams,
    document: { addEventListener() {} },
    window: { location: { pathname: '/', search: '?flowSearch=old', hash: '' } },
    history: { replaceState(_state, _title, url) { context.url = url; } },
  };
  const vm = require('node:vm');
  vm.runInNewContext(appJs, context);
  vm.runInNewContext(`
    stateSyncReady = true;
    holdersSearchQuery = freshSearchQuery = cbSearchQuery = cbtSearchQuery = flowSearchQuery = 'local-only';
    activeTab = 'flows';
    flowChain = 'arbitrum';
    updateUrlState('replace');
  `, context);
  assert.equal(context.url, '/?tab=flows&flowChain=arbitrum');
  assert.match(indexHtml, /name="referrer" content="no-referrer"/);
});

test('page separates market, balance and flow timestamps without duplicate metrics', () => {
  for (const id of ['m-price', 'm-circ', 'balance-status', 'flow-status', 'm-price-src']) {
    assert.equal(extractIds(indexHtml).filter(value => value === id).length, 1, id);
  }
  assert.doesNotMatch(indexHtml, /Live ZRO Price \+ Indexed On-Chain Snapshot/);
  assert.match(appJs, /meta\.balances_updated/);
  assert.match(appJs, /meta\.flows_updated/);
  assert.match(indexHtml, /id="snapshot-banner"/);
  assert.match(indexHtml, /id="header-status-grid"/);
  assert.match(indexHtml, /id="page-loading"/);
  assert.match(indexHtml, /id="detail-drawer"/);
  assert.match(indexHtml, /id="fresh-sort-signal"/);
  assert.match(indexHtml, /id="fresh-filter-pills"/);
  assert.match(indexHtml, /data-fresh-filter="accumulators"/);
  assert.match(indexHtml, /data-fresh-filter="whales"/);
  assert.doesNotMatch(indexHtml, /id="fresh-card"[\s\S]*% of Supply[\s\S]*id="cb-card"/);
  assert.doesNotMatch(indexHtml, /id="cb-card"[\s\S]*% of Supply[\s\S]*id="cbt-card"/);
  assert.match(indexHtml, /table-mobile-holders/);
  assert.doesNotMatch(indexHtml, /Real-time LayerZero token flows/i);
  assert.match(styleCss, /header-status-grid/);
  assert.match(styleCss, /font-display/);
});

function assertFreshWalletIntegrity(holders, integrity) {
  const freshWallets = holders.filter((holder) => holder.type === 'FRESH' || holder.label === 'Fresh Wallet' || holder.fresh === true);
  assert.equal(integrity.fresh_wallets_missing_created, 0, 'fresh wallets should have a creation date');
  assert.equal(
    freshWallets.filter((holder) => !holder.last_flow).length,
    integrity.fresh_wallets_missing_last_flow,
    'fresh-wallet flow diagnostics should match the snapshot',
  );
  for (const holder of freshWallets) {
    assert.equal(holder.label, 'Fresh Wallet', 'fresh wallets should keep the canonical label');
    assert.equal(holder.type, 'FRESH', 'fresh wallets should keep the canonical type');
    assert.ok(holder.wallet_created, 'fresh wallets should have a creation date');
    assert.ok(
      holder.label_manual === true || holder.label_source === 'auto_fresh',
      'fresh wallets should carry a label provenance flag (legacy label_manual or label_source)'
    );
    if (holder.fresh_profile_label) {
      assert.equal(typeof holder.fresh_profile_label, 'string');
    }
  }
}

test('fresh-wallet integrity allows an empty cohort', () => {
  assertFreshWalletIntegrity([{ type: 'WALLET' }], {
    fresh_wallets_missing_created: 0,
    fresh_wallets_missing_last_flow: 0,
  });
});

test('snapshot data remains internally consistent', () => {
  assert.equal(dashboardData.meta.total_supply, dashboardData.total_supply);

  const allocationTotal = Object.values(dashboardData.allocation).reduce((sum, item) => sum + item.pct, 0);
  assert.equal(Number(allocationTotal.toFixed(6)), 100);

  const generatedAt = Date.parse(dashboardData.meta.generated);
  assert.ok(Number.isFinite(generatedAt), 'generated timestamp should be parseable');
  assert.ok(dashboardData.meta.integrity, 'integrity diagnostics should be present on the snapshot');

  assert.ok(Array.isArray(dashboardData.top_holders) && dashboardData.top_holders.length > 100);
  assert.ok(Array.isArray(dashboardData.cb_prime_transfers) && dashboardData.cb_prime_transfers.length > 0);
  assert.ok(Array.isArray(dashboardData.whale_transfers) && dashboardData.whale_transfers.length > 0);
  assert.ok(dashboardData.meta.integrity.whale_transfer_diagnostics, 'whale transfer diagnostics should be present');

  const uniqueAddresses = new Set(dashboardData.top_holders.map((holder) => holder.address.toLowerCase()));
  assert.ok(uniqueAddresses.size > 100, 'snapshot should keep a meaningful unique holder set');

  assertFreshWalletIntegrity(dashboardData.top_holders, dashboardData.meta.integrity);

  for (const period of ['1d', '7d', '30d', '90d', '180d', 'all']) {
    assert.ok(dashboardData.flows[period], `missing flow period ${period}`);
    assert.ok(Array.isArray(dashboardData.flows[period].accumulators), `missing accumulators for ${period}`);
    assert.ok(Array.isArray(dashboardData.flows[period].sellers), `missing sellers for ${period}`);
    const diagnostics = dashboardData.meta.integrity.flow_diagnostics?.[period];
    assert.ok(diagnostics, `missing flow diagnostics for ${period}`);
    const unresolvedRows =
      dashboardData.flows[period].accumulators.filter((item) => item.chain_unresolved).length +
      dashboardData.flows[period].sellers.filter((item) => item.chain_unresolved).length;
    assert.equal(unresolvedRows, diagnostics.chain_unresolved_rows, `flow diagnostics should match unresolved row count in ${period}`);
    assert.equal(
      dashboardData.flows[period].accumulators.length,
      diagnostics.normalized_accumulators,
      `flow diagnostics should match accumulator count in ${period}`,
    );
    assert.equal(
      dashboardData.flows[period].sellers.length,
      diagnostics.normalized_sellers,
      `flow diagnostics should match seller count in ${period}`,
    );
    for (const item of dashboardData.flows[period].accumulators) {
      assert.ok(typeof item.address === 'string' && item.address.startsWith('0x'), `accumulator should expose address in ${period}`);
      assert.ok(Number(item.net_flow || 0) > 0, `accumulator should keep positive net flow in ${period}`);
      assert.ok(typeof item.flow_cohort === 'string', `accumulator should expose flow cohort in ${period}`);
      assert.ok(typeof item.accumulation_source === 'string', `accumulator should expose accumulation source in ${period}`);
      assert.ok(typeof item.flow_score === 'number', `accumulator should expose flow score in ${period}`);
    }
    for (const item of dashboardData.flows[period].sellers) {
      assert.ok(typeof item.address === 'string' && item.address.startsWith('0x'), `seller should expose address in ${period}`);
      assert.ok(Number(item.net_flow || 0) < 0, `seller should keep negative net flow in ${period}`);
      assert.ok(typeof item.flow_cohort === 'string', `seller should expose flow cohort in ${period}`);
      assert.ok(typeof item.seller_profile === 'string', `seller should expose seller profile in ${period}`);
      assert.ok(typeof item.sell_pressure_score === 'number', `seller should expose sell pressure score in ${period}`);
      assert.ok(typeof item.flow_score === 'number', `seller should expose flow score in ${period}`);
    }
  }

  const whaleEventIds = new Set();
  assert.equal(
    dashboardData.whale_transfers.length,
    dashboardData.meta.integrity.whale_transfer_diagnostics.normalized_rows,
    'whale transfer diagnostics should match the visible whale row count',
  );
  for (const transfer of dashboardData.whale_transfers) {
    assert.ok(Number(transfer.value) >= 100000, 'whale transfers should stay above the minimum threshold');
    const eventId = transfer.event_id || `${transfer.tx_hash}:${transfer.from}:${transfer.to}:${transfer.timestamp}:${transfer.type}`;
    assert.ok(!whaleEventIds.has(eventId), 'whale transfers should stay deduplicated by event identity');
    whaleEventIds.add(eventId);
    if (transfer.type === 'CEX_WITHDRAWAL') {
      assert.notEqual(transfer.from_label, transfer.to_label, 'CEX withdrawal rows should not be pure CEX-to-CEX relabels');
    }
  }
  const holderMap = new Map(dashboardData.top_holders.map(holder => [holder.address, holder]));
  const buybackTokens = dashboardData.buybacks.stargate_monthly.reduce((total, row) => total + row.tokens, 0);
  assert.equal(dashboardData.buybacks.stargate_total_tokens, buybackTokens);
  assert.ok(Math.abs(dashboardData.buybacks.supply_pct - buybackTokens / dashboardData.meta.total_supply * 100) < 0.0001, 'Stargate share reconciles with token total');
  for (const bucket of Object.values(dashboardData.flows)) {
    for (const row of [...bucket.accumulators, ...bucket.sellers]) {
      assert.ok(row.retention_ratio >= 0 && row.retention_ratio <= 1, 'period retention stays within 0..1');
      const totalBalance = Object.values(holderMap.get(row.address).balances).reduce((a, b) => a + b, 0);
      assert.ok(Math.abs(row.balance - totalBalance) <= 0.500001, 'flow balance matches tracked holder within integer rounding');
    }
  }
});

test('holders_multichain stays aligned with snapshot metadata for tracked holders', () => {
  const sourceMap = new Map(
    holdersMultichain.holders.map((holder) => [holder.address.toLowerCase(), holder]),
  );

  for (const holder of dashboardData.top_holders) {
    const sourceHolder = sourceMap.get(holder.address.toLowerCase());
    assert.ok(sourceHolder, `holders_multichain should include tracked holder ${holder.address}`);
    assert.equal(sourceHolder.label || '', holder.label || '', `source label should match snapshot for ${holder.address}`);
    assert.equal(sourceHolder.type || '', holder.type || '', `source type should match snapshot for ${holder.address}`);
    assert.equal(Boolean(sourceHolder.label_manual), Boolean(holder.label_manual), `source manual label flag should match snapshot for ${holder.address}`);
  }
});

test('manual source diagnostics run read-only, outside the data writer', () => {
  const [diagnostics, writer] = hourlyWorkflow.split('\n  hourly:');
  assert.match(diagnostics, /workflow_dispatch:[\s\S]*diagnostics:[\s\S]*type: boolean/);
  assert.match(diagnostics, /permissions:\s+contents: read/);
  assert.match(diagnostics, /python refresh_balances\.py --check-sources/);
  assert.doesNotMatch(diagnostics, /DISCORD|git push|contents: write/);
  assert.match(writer, /inputs\.diagnostics != true/);
});

test('queued writers start from the branch tip and never merge generated data', () => {
  for (const workflow of [hourlyWorkflow, fullWorkflow]) {
    assert.match(workflow, /group: layerzero-data-writer/);
    assert.match(workflow, /actions\/checkout@v\d+\s+with:\s+ref: master/);
    assert.match(workflow, /remote=\$\(python scripts\/check_writer\.py\)/);
    assert.match(workflow, /Check files for private data\s+run: python scripts\/check_public\.py/);
    assert.match(workflow, /git rev-parse HEAD/);
    assert.match(workflow, /git push origin HEAD:master/);
    assert.doesNotMatch(workflow, /git (?:pull|rebase)|--force/);
  }
});

test('github workflows normalize snapshots after mutating dashboard data', () => {
  assert.match(fullWorkflow, /Set up Node\.js/);
  assert.match(fullWorkflow, /actions\/setup-node@v6/);
  assert.match(fullWorkflow, /Backfill fresh wallet metadata/);
  assert.match(fullWorkflow, /Normalize dashboard snapshot/);
  assert.match(fullWorkflow, /python sanitize_zro_data\.py --fail-on-anomaly/);
  assert.match(fullWorkflow, /Verify normalized snapshot/);
  assert.match(fullWorkflow, /python verify_palace_rules\.py/);
  assert.match(fullWorkflow, /Run dashboard smoke tests/);
  assert.match(fullWorkflow, /npm test/);
  assert.match(hourlyWorkflow, /Set up Node\.js/);
  assert.match(hourlyWorkflow, /actions\/setup-node@v6/);
  assert.match(hourlyWorkflow, /Backfill fresh metadata/);
  assert.match(hourlyWorkflow, /Normalize dashboard snapshot/);
  assert.match(hourlyWorkflow, /python sanitize_zro_data\.py --fail-on-anomaly/);
  assert.match(hourlyWorkflow, /Verify normalized snapshot/);
  assert.match(hourlyWorkflow, /python verify_palace_rules\.py/);
  assert.match(hourlyWorkflow, /Run dashboard smoke tests/);
  assert.match(hourlyWorkflow, /npm test/);
  assert.match(hourlyWorkflow, /git diff --quiet zro_data\.json holders_multichain\.json/);
  assert.match(hourlyWorkflow, /git add zro_data\.json holders_multichain\.json/);
});

test('sanitize fail-on-anomaly only fails on remaining integrity issues', () => {
  assert.match(sanitizeEntrypoint, /remaining_integrity_issues/);
  assert.match(sanitizeEntrypoint, /fresh_wallets_missing_created/);
  assert.match(sanitizeEntrypoint, /Fresh wallets missing last flow/);
  assert.doesNotMatch(sanitizeEntrypoint, /if args\.fail_on_anomaly and \(duplicate_records_removed > 0 or anomaly_count > 0\)/);
  assert.doesNotMatch(sanitizeEntrypoint, /remaining_integrity_issues = \([\s\S]*fresh_wallets_missing_last_flow/);
});

test('verify palace rules skips optional local brain data gracefully in CI', () => {
  assert.match(verifyPalaceEntrypoint, /MemPalace skipped in CI/);
  assert.match(verifyPalaceEntrypoint, /os\.environ\.get\("CI", ""\)\.lower\(\) == "true"/);
  assert.match(verifyPalaceEntrypoint, /sys\.exit\(verify_palace_rules\(\)\)/);
});

test('app.js anchors relative filters and labels to the snapshot timestamp', () => {
  assert.match(appJs, /function getSnapshotReferenceMs\(/);
  assert.match(appJs, /function getSnapshotReferenceSec\(/);
  assert.match(appJs, /formatDaysAgoFromSnapshot/);
  assert.match(appJs, /const nowSec = getSnapshotReferenceSec\(\)/);
});

test('premium mobile tables expose drawer and loading primitives', () => {
  assert.match(appJs, /function setLoadingState\(/);
  assert.match(appJs, /function openDetailDrawer\(/);
  assert.match(appJs, /function closeDetailDrawer\(/);
  assert.match(appJs, /function buildWalletDrawerPayload\(/);
  assert.match(appJs, /data-detail-key/);
  assert.match(appJs, /tableEmptyStateHTML/);
  assert.match(styleCss, /page-loading/);
  assert.match(styleCss, /detail-drawer/);
  assert.match(styleCss, /table-mobile-holders/);
});

test('coinbase transfer toolbar keeps a CSS-driven search width and selectable dropdown', () => {
  assert.match(indexHtml, /class="flow-toolbar cbt-toolbar"/);
  assert.match(indexHtml, /id="cbt-type-dropdown"/);
  assert.match(appJs, /function closeFloatingMenus\(/);
  assert.match(appJs, /document\.addEventListener\('pointerdown', handleDocumentPointerDown\)/);
  assert.match(styleCss, /\.cbt-toolbar \.search-wrap/);
  assert.match(styleCss, /\.cbt-type-menu \{[^}]*z-index:140;/);
});

test('coinbase transfer table exposes a dedicated date column with URL-aware sorting', () => {
  assert.match(appJs, /let cbtPage=1, cbtTypeFilter='ALL', cbtPeriodDays=0, cbtSearchQuery='', cbtSortKey='date', cbtSortDir='desc';/);
  assert.match(appJs, /const CBT_COLUMNS = \[\s*\{ id:'date', header:'Date'/);
  assert.match(appJs, /function renderCbtDateCell\(timestamp\)/);
  assert.match(appJs, /function toggleCbtSort\(key\)/);
  assert.match(appJs, /cbtSortKey = pickAllowedValue\(rawCbtSort, \['date', 'amount'\], 'date'\)/);
  assert.match(appJs, /if \(cbtSortKey !== 'date'\) params\.set\('cbtSort', cbtSortKey\)/);
  assert.match(appJs, /if \(cbtSortDir !== 'desc'\) params\.set\('cbtDir', cbtSortDir\)/);
  assert.match(styleCss, /\.cbt-date-cell/);
  assert.match(styleCss, /#cbt-card \.cbt-col-date/);
});

test('fresh wallets default to signal-ranked sorting for accumulator discovery', () => {
  assert.match(appJs, /let freshPage=1, freshSearchQuery='', freshSortKey='signal', freshSortDir='desc', freshFilterMode='all';/);
  assert.match(appJs, /freshFilterMode = pickAllowedValue\(params\.get\('freshFilter'\), \['all', 'accumulators', 'whales'\], 'all'\)/);
  assert.match(appJs, /freshSortKey = pickAllowedValue\(params\.get\('freshSort'\), \['signal', 'date', 'flow', 'balance'\], 'signal'\)/);
  assert.match(appJs, /if \(freshSortKey === 'signal'\)/);
  assert.match(appJs, /strong accumulator signals/);
  assert.match(appJs, /matchesFreshFilter/);
  assert.match(appJs, /FRESH_FILTER_LABELS/);
  assert.match(appJs, /Whale Accumulators/);
  assert.match(styleCss, /accent-amber/);
  assert.match(appJs, /setFreshFilter\(freshFilterTarget\.dataset\.freshFilterTarget\)/);
  assert.match(styleCss, /fresh-stat-clickable/);
});
