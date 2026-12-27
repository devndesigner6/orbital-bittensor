import { createPublicClient, http, parseAbi } from "viem";
import { color, typography } from "@/constants";
import { bandLabel, NUM_BANDS } from "@/lib/bands";
import { ForecastCheckout } from "./ForecastCheckout";

type Status = {
  block: number;
  neurons: { uid: number; hotkey: string; validator: boolean }[];
};
type Ladder = {
  epoch: number;
  netuid: number;
  miner_hotkey: string;
  band_ppm: number[];
  weight_block_hash: string;
  weight_verified_block: number;
  market_start_hash?: string;
  market_end_hash?: string;
  rankings?: {
    uid: number;
    miner_hotkey: string;
    reward: number;
    ladder_skill: number;
    forecast_history_count: number;
    weight: number;
  }[];
};

const metagraph = parseAbi([
  "function getUidCount(uint16 netuid) view returns (uint16)",
  "function getHotkey(uint16 netuid, uint16 uid) view returns (bytes32)",
  "function getValidatorStatus(uint16 netuid, uint16 uid) view returns (bool)",
]);
const client = createPublicClient({ transport: http("https://test.chain.opentensor.ai", { timeout: 6000, retryCount: 1 }) });
const precompile = "0x0000000000000000000000000000000000000802";

async function loadStatus(): Promise<Status | null> {
  try {
    if (await client.getChainId() !== 945) return null;
    const count = await client.readContract({ address: precompile, abi: metagraph, functionName: "getUidCount", args: [744] });
    if (count < 1 || count > 256) return null;
    const [block, neurons] = await Promise.all([
      client.getBlockNumber(),
      Promise.all(Array.from({ length: count }, async (_, uid) => {
        const [hotkey, validator] = await Promise.all([
          client.readContract({ address: precompile, abi: metagraph, functionName: "getHotkey", args: [744, uid] }),
          client.readContract({ address: precompile, abi: metagraph, functionName: "getValidatorStatus", args: [744, uid] }),
        ]);
        return { uid, hotkey, validator };
      })),
    ]);
    return { block: Number(block), neurons };
  } catch {
    return null;
  }
}

async function loadLadder(): Promise<{ ladder: Ladder | null; state: "ok" | "pending" | "unconfigured" | "unavailable" }> {
  const endpoint = process.env.ORBITAL_SUBNET_API_URL;
  if (!endpoint) return { ladder: null, state: "unconfigured" };
  try {
    const response = await fetch(new URL("/v1/ladder", endpoint), {
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });
    if (response.status === 503 && (await response.json()).detail === "No settled ladder available") {
      return { ladder: null, state: "pending" };
    }
    if (!response.ok) return { ladder: null, state: "unavailable" };
    const value = await response.json() as Ladder;
    return validLadder(value) ? { ladder: value, state: "ok" } : { ladder: null, state: "unavailable" };
  } catch {
    return { ladder: null, state: "unavailable" };
  }
}

function validLadder(value: Ladder | null): value is Ladder {
  return !!value && value.netuid === 744 && Number.isSafeInteger(value.epoch) &&
    Array.isArray(value.band_ppm) && value.band_ppm.length === NUM_BANDS &&
    value.band_ppm.every((n) => Number.isSafeInteger(n) && n >= 0) &&
    value.band_ppm.reduce((sum, n) => sum + n, 0) === 1_000_000 &&
    typeof value.miner_hotkey === "string" && value.miner_hotkey.length > 0 &&
    Number.isSafeInteger(value.weight_verified_block) && value.weight_verified_block > 0 &&
    typeof value.weight_block_hash === "string" && /^0x[0-9a-f]{64}$/i.test(value.weight_block_hash);
}

function rankedMiners(ladder: Ladder) {
  if (!Array.isArray(ladder.rankings) || ladder.rankings.length > 256) return [];
  return ladder.rankings.filter((row) => row && typeof row.miner_hotkey === "string" &&
    Number.isSafeInteger(row.uid) && Number.isFinite(row.reward) && Number.isFinite(row.ladder_skill) &&
    Number.isSafeInteger(row.forecast_history_count) && Number.isFinite(row.weight));
}

const method = [
  ["01", "Commit & Reveal", "Registered miners commit a 31-band allocation and a 7-day USDC/USDT0 depeg forecast, then reveal after the observation window closes."],
  ["02", "Replay & Score", "Validators replay finalized Arbitrum One trades and seeded stress waves on the Orbital hook and a Uniswap v3 benchmark (20% history / 50% unseen / 30% stress)."],
  ["03", "Set Weights", "Combined 70% ladder + 30% rolling Brier forecast scores become rank-based, commit-reveal timelocked weights on Bittensor Testnet."],
] as const;

const scoringRules = [
  ["Ladder blend", "20% historical · 50% unseen · 30% worst-quarter stress"],
  ["Forecast score", "30% weight · rolling 8 resolved 7-day Brier windows"],
  ["Band cap", "50% max allocation per band (500,000 ppm)"],
  ["Copy filter", "1% L1 distance rejects later duplicate commits"],
  ["Weighting", "Rank-based with ties, ≥2 distinct eligible miners"],
] as const;

export async function SubnetDashboard() {
  const [status, ladderResult] = await Promise.all([loadStatus(), loadLadder()]);
  const ladder = ladderResult.ladder;
  const rankings = ladder ? rankedMiners(ladder) : [];
  const maxAllocation = ladder ? Math.max(...ladder.band_ppm, 1) : 1;
  const miners = status?.neurons.filter((n) => !n.validator) ?? [];
  const validators = status?.neurons.filter((n) => n.validator) ?? [];
  const ladderMessage = ladderResult.state === "pending"
    ? "The first ladder will appear here after its weights are confirmed on Bittensor Testnet."
    : "Ladder data is temporarily unavailable.";
  return (
    <section id="network" className="w-full max-w-7xl mx-auto px-6 py-12 md:py-20 scroll-mt-16">
      <p className="uppercase tracking-widest text-xs" style={{ color: color.textMuted, fontFamily: typography.p3.family }}>Bittensor Testnet / NetUID 744</p>
      <h1 className="mt-5 text-[clamp(3.7rem,13vw,12rem)] leading-[0.9] font-medium tracking-[-0.075em]" style={{ color: color.textPrimary }}>Orbital</h1>
      <h2 className="mt-9 max-w-4xl text-3xl md:text-5xl tracking-tight" style={{ color: color.textPrimary }}>A Bittensor subnet for stablecoin liquidity.</h2>
      <p className="mt-8 max-w-2xl text-lg leading-relaxed" style={{ color: color.textMuted }}>
        Miners submit allocations across 31 depeg bands and forecast the risk that USDC and USDT0 move away from parity. Validators replay finalized trades and score the submissions on Bittensor.
      </p>
      <div className="mt-8 flex flex-wrap gap-3">
        <a href="#ladder" className="border px-4 py-2 text-sm" style={{ background: color.textPrimary, color: color.bg }}>View the allocation</a>
        <a href="#forecast" className="border px-4 py-2 text-sm" style={{ borderColor: color.border, color: color.textPrimary }}>Forecast API</a>
        <a href="#participate" className="border px-4 py-2 text-sm" style={{ borderColor: color.border, color: color.textPrimary }}>Run a miner</a>
      </div>
      <div className="mt-12 grid gap-px border sm:grid-cols-2 md:grid-cols-4" style={{ borderColor: color.border, background: color.border }}>
        {[
          ["SUBNET", "744"],
          ["VALIDATORS", status ? String(validators.length) : "Unavailable"],
          ["REGISTERED MINERS", status ? String(miners.length) : "Unavailable"],
          ["LIVE TESTNET BLOCK", status ? status.block.toLocaleString("en-US") : "Unavailable"],
        ].map(([label, value]) => (
          <div key={label} className="p-6" style={{ background: color.bg }}>
            <p className="text-xs tracking-widest" style={{ color: color.textMuted }}>{label}</p>
            <p className="mt-4 text-3xl tabular-nums" style={{ color: color.textPrimary }}>{value}</p>
          </div>
        ))}
      </div>
      <div id="ladder" className="mt-16 grid gap-10 border-t pt-8 md:grid-cols-[1fr_2fr] scroll-mt-20" style={{ borderColor: color.border }}>
        <div>
          <h2 className="text-2xl" style={{ color: color.textPrimary }}>Latest settled ladder</h2>
          <p className="mt-3 leading-relaxed" style={{ color: color.textMuted }}>
            Shows the best-scoring allocation across Orbital’s 31 bands once timelocked weights are confirmed on NetUID 744.
          </p>
        </div>
        {ladder ? <div>
          <p className="break-all text-sm" style={{ color: color.textMuted }}>
            Epoch {ladder.epoch} · Miner {ladder.miner_hotkey}
            {" · Verified block "}{ladder.weight_verified_block.toLocaleString("en-US")}
          </p>
          <div className="mt-6 grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-6">
            {ladder.band_ppm.map((allocation, band) => <div key={band} className="border-t pt-3" style={{ borderColor: color.border }}>
              <p className="text-xs" style={{ color: color.textMuted }}>{bandLabel(band)}</p>
              <p className="mt-1 tabular-nums" style={{ color: color.textPrimary }}>{allocation / 10_000}%</p>
              <div className="mt-2 h-1.5 w-full" style={{ background: color.surface2 }}>
                <div
                  className="h-full"
                  style={{
                    width: `${(allocation / maxAllocation) * 100}%`,
                    background: color.accent,
                  }}
                />
              </div>
            </div>)}
          </div>
          <p className="mt-6 break-all text-xs" style={{ color: color.textMuted }}>Weight block {ladder.weight_block_hash}</p>
          <a href="/app/pools" className="mt-4 inline-block text-sm underline" style={{ color: color.textPrimary }}>Open pools to add liquidity</a>
        </div> : <p className="text-lg" style={{ color: color.textPrimary }}>{ladderMessage}</p>}
      </div>
      {rankings.length > 0 && <div className="mt-12 overflow-x-auto border-t pt-8" style={{ borderColor: color.border }}>
        <h2 className="text-2xl" style={{ color: color.textPrimary }}>Verified miner results</h2>
        <p className="mt-2 text-sm" style={{ color: color.textMuted }}>Ladder skill measures performance against the uniform allocation. Zero is the baseline.</p>
        <table className="mt-5 w-full min-w-max text-left text-sm" style={{ color: color.textPrimary }}>
          <thead style={{ color: color.textMuted }}>
            <tr>{["Miner", "Ladder skill", "Resolved forecasts", "Composite score", "Weight share"].map((column) =>
              <th scope="col" key={column} className="px-4 py-2 font-medium">{column}</th>)}</tr>
          </thead>
          <tbody>{rankings.map((row) => (
            <tr key={row.uid} className="border-t" style={{ borderColor: color.border }}>
              <th scope="row" className="px-4 py-2 font-medium" title={row.miner_hotkey}>UID {row.uid}</th>
              <td className="px-4 py-2 tabular-nums">{row.ladder_skill.toFixed(4)}</td>
              <td className="px-4 py-2 tabular-nums">{row.forecast_history_count}</td>
              <td className="px-4 py-2 tabular-nums">{row.reward.toFixed(4)}</td>
              <td className="px-4 py-2 tabular-nums">{(row.weight * 100).toFixed(2)}%</td>
            </tr>
          ))}</tbody>
        </table>
      </div>}
      <div className="mt-16 grid gap-8 border-t pt-8 md:grid-cols-3" style={{ borderColor: color.border }}>
        {method.map(([number, title, description]) => <article key={number} className="border-b pb-8" style={{ borderColor: color.border }}>
          <p className="text-xs" style={{ color: color.textMuted }}>{number}</p>
          <h2 className="mt-5 text-2xl" style={{ color: color.textPrimary }}>{title}</h2>
          <p className="mt-4 leading-relaxed" style={{ color: color.textMuted }}>{description}</p>
        </article>)}
      </div>
      <div id="forecast" className="mt-16 grid gap-10 border-t pt-8 md:grid-cols-2 scroll-mt-20" style={{ borderColor: color.border }}>
        <div>
          <h2 className="text-2xl" style={{ color: color.textPrimary }}>Scoring &amp; anti-gaming</h2>
          <dl className="mt-5 divide-y border-t border-b text-sm" style={{ borderColor: color.border }}>
            {scoringRules.map(([label, detail]) => (
              <div key={label} className="grid grid-cols-[120px_1fr] gap-4 py-3">
                <dt style={{ color: color.textMuted }}>{label}</dt>
                <dd style={{ color: color.textPrimary }}>{detail}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div>
          <h2 className="text-2xl" style={{ color: color.textPrimary }}>Paid forecast API</h2>
          <p className="mt-3 leading-relaxed" style={{ color: color.textMuted }}>
            Read the settled 31-band allocation for free at <code style={{ fontFamily: "var(--font-mono)", color: color.textPrimary }}>GET /v1/ladder</code>.
            Request weighted 7-day USDC/USDT0 depeg probabilities at <code style={{ fontFamily: "var(--font-mono)", color: color.textPrimary }}>GET /v1/forecast</code> using x402 v2 headers (<code style={{ fontFamily: "var(--font-mono)" }}>orbital-tao-transfer</code>, 0.001 test TAO on Bittensor EVM Testnet chain 945).
          </p>
          <p className="mt-4 text-sm" style={{ color: color.textMuted }}>
            Purchases open once a forecast has resolved scoring history and the payment service is enabled.
          </p>
          <ForecastCheckout />
          <a href="https://arbiscan.io/block/537057760" className="mt-4 block text-sm underline" style={{ color: color.textPrimary }}>
            First resolved forecast · epoch 24,166
          </a>
          <a href="https://github.com/devndesigner6/orbital-bittensor/blob/main/subnet/PLAN.md" className="mt-4 inline-block text-sm underline" style={{ color: color.textPrimary }}>
            View payment &amp; verification runbook
          </a>
        </div>
      </div>
      {status && <div id="participants" className="mt-16 border-t pt-8 scroll-mt-20" style={{ borderColor: color.border }}>
        <h2 className="text-2xl" style={{ color: color.textPrimary }}>Registered participants</h2>
        <div className="mt-6 divide-y border-t border-b text-sm" style={{ borderColor: color.border }}>
          {[...validators, ...miners].map((n) => (
            <div key={n.uid} className="grid gap-2 py-3 sm:grid-cols-[72px_100px_1fr]" style={{ color: color.textMuted }}>
              <span className="tabular-nums" style={{ color: color.textPrimary }}>UID {n.uid}</span>
              <span>{n.validator ? "Validator" : "Miner"}</span>
              <code className="break-all" style={{ fontFamily: "var(--font-mono)" }}>{n.hotkey}</code>
            </div>
          ))}
        </div>
      </div>}
      <section id="participate" className="mt-16 scroll-mt-20 border-t pt-8" style={{ borderColor: color.border }}>
        <h2 className="text-2xl" style={{ color: color.textPrimary }}>Participate in Orbital</h2>
        <div className="mt-5 grid gap-6 md:grid-cols-3" style={{ color: color.textMuted }}>
          <div>
            <h3 className="font-medium" style={{ color: color.textPrimary }}>Liquidity providers</h3>
            <p className="mt-2">Browse the network and allocations without connecting a wallet. Apply an allocation yourself once the first ladder settles.</p>
          </div>
          <div>
            <h3 className="font-medium" style={{ color: color.textPrimary }}>Miners</h3>
            <p className="mt-2">Register a Bittensor Testnet hotkey on NetUID 744. Run the reference miner and publish a reachable endpoint so validators can discover it.</p>
          </div>
          <div>
            <h3 className="font-medium" style={{ color: color.textPrimary }}>Validators</h3>
            <p className="mt-2">Get a testnet validator permit, collect signed submissions, and run the replay and scoring worker.</p>
          </div>
        </div>
        <a href="https://github.com/devndesigner6/orbital-bittensor#run-miners-validator-and-api" className="mt-6 inline-block underline" style={{ color: color.textPrimary }}>Read the operator guide</a>
      </section>
    </section>
  );
}
