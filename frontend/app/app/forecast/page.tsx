import type { Metadata } from "next";
import Link from "next/link";
import { ForecastCheckout } from "@/components/home/ForecastCheckout";
import { color } from "@/constants";

export const metadata: Metadata = { title: "Depeg forecasts | Orbital" };
export const dynamic = "force-dynamic";

export default function ForecastPage() {
  return (
    <section className="mx-auto w-full max-w-5xl py-10 md:py-16" style={{ color: color.textPrimary }}>
      <header className="max-w-3xl">
        <p className="text-sm" style={{ color: color.textMuted }}>Bittensor Testnet · NetUID 744</p>
        <h1 className="mt-4 text-4xl tracking-tight md:text-6xl">Depeg forecasts</h1>
        <p className="mt-4 text-lg" style={{ color: color.textMuted }}>
          See how Orbital miners scored on USDC/USDT0 and check for a current seven-day forecast.
        </p>
      </header>
      <div className="mt-10 grid gap-6 md:grid-cols-2">
        <section className="border p-5 sm:p-6" style={{ borderColor: color.border }}>
          <h2 className="text-2xl">Current forecast</h2>
          <p className="mt-3 text-sm leading-relaxed" style={{ color: color.textMuted }}>
            When available, a forecast costs 0.001 test TAO on Bittensor EVM Testnet. You approve the transfer in your wallet.
          </p>
          <ForecastCheckout />
        </section>
        <section className="border p-5 sm:p-6" style={{ borderColor: color.border }}>
          <h2 className="text-2xl">First resolved forecast</h2>
          <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 text-sm">
            <dt style={{ color: color.textMuted }}>Market</dt><dd>USDC/USDT0</dd>
            <dt style={{ color: color.textMuted }}>Epoch</dt><dd>24,166</dd>
            <dt style={{ color: color.textMuted }}>Brier skill</dt><dd>+0.000754</dd>
          </dl>
          <p className="mt-4 text-sm" style={{ color: color.textMuted }}>
            The baseline miner’s forecast scored 0.0754% better than the reference forecast on this window.
          </p>
          <div className="mt-4 flex flex-wrap gap-x-4 gap-y-2 text-sm">
            <a className="underline" href="https://arbiscan.io/block/537057760">Resolution block</a>
            <a className="underline" href="https://github.com/devndesigner6/orbital-bittensor/blob/main/subnet/PLAN.md#testnet-payment-and-verification">Scoring evidence</a>
          </div>
        </section>
      </div>
      <Link href="/app/subnet#ladder" className="mt-8 inline-block text-sm underline">View the subnet and liquidity ladder</Link>
    </section>
  );
}
