import { createPublicClient, http, parseAbi } from "viem";
import { color, typography } from "@/constants";
import { bandLabel, NUM_BANDS } from "@/lib/bands";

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

async function loadLadder(): Promise<Ladder | null> {
  const endpoint = process.env.ORBITAL_SUBNET_API_URL;
  if (!endpoint) return null;
  try {
    const response = await fetch(new URL("/v1/ladder", endpoint), {
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });
    return response.ok ? await response.json() as Ladder : null;
  } catch {
    return null;
  }
}

function validLadder(value: Ladder | null): value is Ladder {
  return !!value && value.netuid === 744 && Number.isSafeInteger(value.epoch) &&
    Array.isArray(value.band_ppm) && value.band_ppm.length === NUM_BANDS &&
    value.band_ppm.every((n) => Number.isSafeInteger(n) && n >= 0) &&
    value.band_ppm.reduce((sum, n) => sum + n, 0) === 1_000_000 &&
    typeof value.weight_block_hash === "string";
}

const method = [
  ["01", "Submit", "Registered miners commit a 31 band liquidity allocation and a stablecoin risk forecast, then reveal the signed proposal."],
  ["02", "Verify", "The validator scores proposals against finalized market events and replays allocations against the Orbital hook."],
  ["03", "Reward", "Verified scores become Bittensor Testnet weights. Liquidity providers can inspect a settled allocation before using it."],
] as const;

export async function SubnetDashboard() {
  const [rawStatus, rawLadder] = await Promise.all([
    loadStatus(), loadLadder(),
  ]);
  const status = rawStatus;
  const ladder = validLadder(rawLadder) ? rawLadder : null;
  const miners = status?.neurons.filter((n) => !n.validator) ?? [];
  const validators = status?.neurons.filter((n) => n.validator) ?? [];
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
        <a href="#participate" className="border px-4 py-2 text-sm" style={{ borderColor: color.border, color: color.textPrimary }}>Run a miner</a>
      </div>
      <div className="mt-12 grid gap-px border md:grid-cols-3" style={{ borderColor: color.border, background: color.border }}>
        {[["SUBNET", "744"], ["REGISTERED MINERS", status ? String(miners.length) : "Unavailable"],
          ["LIVE TESTNET BLOCK", status ? status.block.toLocaleString("en-US") : "Unavailable"]].map(([label, value]) => (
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
            The ladder shows how the miner with the highest ladder score distributes capital across Orbital’s bands. Liquidity providers can use those percentages to plan their own positions.
          </p>
        </div>
        {ladder ? <div>
          <p className="text-sm" style={{ color: color.textMuted }}>Epoch {ladder.epoch} · Miner {ladder.miner_hotkey}</p>
          <div className="mt-6 grid grid-cols-3 gap-4 sm:grid-cols-5 lg:grid-cols-6">
            {ladder.band_ppm.map((allocation, band) => <div key={band} className="border-t pt-3" style={{ borderColor: color.border }}>
              <p className="text-xs" style={{ color: color.textMuted }}>{bandLabel(band)}</p>
              <p className="mt-1 tabular-nums" style={{ color: color.textPrimary }}>{allocation / 10_000}%</p>
            </div>)}
          </div>
          <p className="mt-6 break-all text-xs" style={{ color: color.textMuted }}>Weight block {ladder.weight_block_hash}</p>
        </div> : <p className="text-lg" style={{ color: color.textPrimary }}>Awaiting the first verified settlement.</p>}
      </div>
      <div className="mt-16 grid gap-8 border-t pt-8 md:grid-cols-3" style={{ borderColor: color.border }}>
        {method.map(([number, title, description]) => <article key={number} className="border-b pb-8" style={{ borderColor: color.border }}>
          <p className="text-xs" style={{ color: color.textMuted }}>{number}</p>
          <h2 className="mt-5 text-2xl" style={{ color: color.textPrimary }}>{title}</h2>
          <p className="mt-4 leading-relaxed" style={{ color: color.textMuted }}>{description}</p>
        </article>)}
      </div>
      {status && <div id="participants" className="mt-16 border-t pt-8 scroll-mt-20" style={{ borderColor: color.border }}>
        <h2 className="text-2xl" style={{ color: color.textPrimary }}>Registered participants</h2>
        <div className="mt-6 space-y-3 text-sm" style={{ color: color.textMuted }}>
          {[...validators, ...miners].map((n) => <p key={n.uid} className="break-all">UID {n.uid} · {n.validator ? "Validator" : "Miner"} · {n.hotkey}</p>)}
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
        <a href="https://github.com/devndesigner6/orbital-bittensor#miner-validator-and-api" className="mt-6 inline-block underline" style={{ color: color.textPrimary }}>Read the operator guide</a>
      </section>
    </section>
  );
}
