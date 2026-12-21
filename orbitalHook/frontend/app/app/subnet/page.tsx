import Link from "next/link";
import { createPublicClient, http, parseAbi } from "viem";
import { color, typography } from "@/constants";

export const dynamic = "force-dynamic";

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
const client = createPublicClient({ transport: http("https://test.chain.opentensor.ai", { timeout: 8000 }) });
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
    Array.isArray(value.band_ppm) && value.band_ppm.length === 31 &&
    value.band_ppm.every((n) => Number.isSafeInteger(n) && n >= 0) &&
    value.band_ppm.reduce((sum, n) => sum + n, 0) === 1_000_000 &&
    typeof value.weight_block_hash === "string";
}

const method = [
  ["01", "Submit", "Registered miners commit a 31 band liquidity allocation and a stablecoin risk forecast, then reveal the signed proposal."],
  ["02", "Verify", "The validator scores proposals against finalized market events and replays allocations against the Orbital hook."],
  ["03", "Reward", "Verified scores become Bittensor Testnet weights. Liquidity providers can inspect a settled allocation before using it."],
] as const;

export default async function SubnetPage() {
  const [rawStatus, rawLadder] = await Promise.all([
    loadStatus(), loadLadder(),
  ]);
  const status = rawStatus;
  const ladder = validLadder(rawLadder) ? rawLadder : null;
  const miners = status?.neurons.filter((n) => !n.validator) ?? [];
  const validators = status?.neurons.filter((n) => n.validator) ?? [];
  return (
    <section className="w-full max-w-6xl mx-auto px-5 py-16 md:py-24">
      <p className="uppercase tracking-widest text-xs" style={{ color: color.textMuted, fontFamily: typography.p3.family }}>Orbital / Bittensor Testnet</p>
      <h1 className="mt-8 max-w-4xl text-5xl md:text-7xl tracking-tight" style={{ color: color.textPrimary }}>Liquidity is a competition.</h1>
      <p className="mt-8 max-w-2xl text-lg leading-relaxed" style={{ color: color.textMuted }}>
        Miners compete to allocate liquidity across Orbital&apos;s 31 depeg bands and forecast stablecoin risk. Validators check their work against finalized trades and publish weights on Bittensor.
      </p>
      <div className="mt-12 grid gap-px border md:grid-cols-3" style={{ borderColor: color.border, background: color.border }}>
        {[["SUBNET", "744"], ["REGISTERED MINERS", status ? String(miners.length) : "Unavailable"],
          ["LIVE TESTNET BLOCK", status ? status.block.toLocaleString("en-US") : "Unavailable"]].map(([label, value]) => (
          <div key={label} className="p-6" style={{ background: color.bg }}>
            <p className="text-xs tracking-widest" style={{ color: color.textMuted }}>{label}</p>
            <p className="mt-4 text-3xl tabular-nums" style={{ color: color.textPrimary }}>{value}</p>
          </div>
        ))}
      </div>
      <div className="mt-16 grid gap-10 border-t pt-8 md:grid-cols-[1fr_2fr]" style={{ borderColor: color.border }}>
        <div>
          <h2 className="text-2xl" style={{ color: color.textPrimary }}>Latest settled ladder</h2>
          <p className="mt-3 leading-relaxed" style={{ color: color.textMuted }}>
            The allocation appears only after a miner submission is scored and its weights are submitted on testnet.
          </p>
        </div>
        {ladder ? <div>
          <p className="text-sm" style={{ color: color.textMuted }}>Epoch {ladder.epoch} · Miner {ladder.miner_hotkey}</p>
          <div className="mt-6 grid grid-cols-3 gap-4 sm:grid-cols-5 lg:grid-cols-6">
            {ladder.band_ppm.map((allocation, band) => <div key={band} className="border-t pt-3" style={{ borderColor: color.border }}>
              <p className="text-xs" style={{ color: color.textMuted }}>Band {band + 1}</p>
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
      {status && <div className="mt-16 border-t pt-8" style={{ borderColor: color.border }}>
        <h2 className="text-2xl" style={{ color: color.textPrimary }}>Registered participants</h2>
        <div className="mt-6 space-y-3 text-sm" style={{ color: color.textMuted }}>
          {[...validators, ...miners].map((n) => <p key={n.uid} className="break-all">UID {n.uid} · {n.validator ? "Validator" : "Miner"} · {n.hotkey}</p>)}
        </div>
      </div>}
      <p className="mt-16 text-sm" style={{ color: color.textMuted }}>
        Market input: finalized USDC/USDT0 trades on Arbitrum One. <Link href="/app/pools" className="underline">Explore Orbital pools</Link>.
      </p>
    </section>
  );
}
