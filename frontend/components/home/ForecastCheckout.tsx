"use client";

import { useEffect, useRef, useState } from "react";
import { createWalletClient, custom, defineChain, isAddress, type Address, type EIP1193Provider, type Hex } from "viem";
import { color } from "@/constants";

const testnet = defineChain({
  id: 945,
  name: "Bittensor EVM Testnet",
  nativeCurrency: { name: "Test TAO", symbol: "TAO", decimals: 18 },
  rpcUrls: { default: { http: ["https://test.chain.opentensor.ai"] } },
  testnet: true,
});
const endpoint = "/api/forecast";
const pendingKey = "orbital-forecast-testnet-proof";

type Offer = {
  scheme: string;
  network: string;
  amount: string;
  asset: string;
  payTo: Address;
  extra: { transactionData: Hex; expiresAt: number };
};
type Quote = { resource: { url: string }; accepts: [Offer] };
type Forecast = { resolves_at: number; miner_count: number; thresholds: { threshold_bps: number; probability_ppm: number }[] };

export function ForecastCheckout() {
  const [quote, setQuote] = useState<Quote>();
  const [forecast, setForecast] = useState<Forecast>();
  const [transaction, setTransaction] = useState<Hex>();
  const [message, setMessage] = useState("");
  const [availability, setAvailability] = useState("");
  const [hasProof, setHasProof] = useState(false);
  const [busy, setBusy] = useState(false);
  const pendingProof = useRef<string | null>(null);
  const sending = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    try {
      setHasProof(!!sessionStorage.getItem(pendingKey));
    } catch {
      setMessage("Enable browser session storage to keep your payment proof.");
    }
    fetch(endpoint + "?status=1", { signal: controller.signal })
      .then((response) => response.ok ? response.json() : null)
      .then((value) => setAvailability(value?.status ?? "data_unavailable"))
      .catch(() => { if (!controller.signal.aborted) setAvailability("data_unavailable"); });
    return () => controller.abort();
  }, []);

  async function redeem(proof: string) {
    const response = await fetch(endpoint, { headers: { "PAYMENT-SIGNATURE": proof } });
    if (response.status === 425) {
      setMessage("Waiting for Testnet confirmation. Check payment again in a moment.");
      return;
    }
    if (!response.ok) throw new Error((await response.json()).detail ?? "Could not verify the payment.");
    const receipt = response.headers.get("PAYMENT-RESPONSE");
    if (!receipt) throw new Error("The payment receipt is temporarily unavailable.");
    const verified = JSON.parse(atob(receipt));
    const submitted = JSON.parse(atob(proof)).payload.transactionHash;
    if (!verified.success || verified.network !== "eip155:945"
      || !/^0x[0-9a-f]{64}$/i.test(verified.transaction)
      || verified.transaction.toLowerCase() !== submitted.toLowerCase()) throw new Error("The network receipt could not be verified.");
    const result = await response.json() as Forecast;
    setTransaction(verified.transaction);
    setForecast(result);
    setMessage("");
  }

  async function check() {
    setBusy(true);
    setMessage("");
    try {
      const proof = pendingProof.current ?? sessionStorage.getItem(pendingKey);
      if (proof) {
        await redeem(proof);
        return;
      }
      const status = await fetch(endpoint + "?status=1");
      if (!status.ok) throw new Error("Forecast service is temporarily unavailable.");
      const availability = (await status.json()).status;
      setAvailability(availability);
      if (availability !== "ready") {
        return;
      }
      const response = await fetch(endpoint);
      const header = response.headers.get("PAYMENT-REQUIRED");
      if (response.status !== 402 || !header) throw new Error("A Testnet quote is unavailable. Try again in a moment.");
      const next = JSON.parse(atob(header)) as Quote;
      const offer = next.accepts?.[0];
      if (!offer || offer.scheme !== "orbital-tao-transfer" || offer.network !== "eip155:945"
        || offer.amount !== "1000000000000000" || !/^0x0{40}$/.test(offer.asset)
        || !isAddress(offer.payTo) || /^0x0{40}$/.test(offer.payTo)
        || !/^0x[0-9a-f]{64}$/i.test(offer.extra?.transactionData)
        || !Number.isSafeInteger(offer.extra.expiresAt) || !next.resource?.url) {
        throw new Error("The payment quote could not be verified.");
      }
      setQuote(next);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Forecast service is temporarily unavailable.");
    } finally {
      setBusy(false);
    }
  }

  async function pay(current: Quote) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setMessage("");
    try {
      const existing = pendingProof.current ?? sessionStorage.getItem(pendingKey);
      if (existing) {
        setQuote(undefined);
        await redeem(existing);
        return;
      }
      const provider = (window as Window & { ethereum?: EIP1193Provider }).ethereum;
      if (!provider) throw new Error("Open Orbital in a browser with an EVM wallet, such as MetaMask.");
      const wallet = createWalletClient({ chain: testnet, transport: custom(provider) });
      const [account] = await wallet.requestAddresses();
      if (!account) throw new Error("Select an account in your wallet.");
      if (await wallet.getChainId() !== testnet.id) {
        try {
          await wallet.switchChain({ id: testnet.id });
        } catch (error) {
          if ((error as { code?: number }).code !== 4902) throw error;
          await wallet.addChain({ chain: testnet });
          await wallet.switchChain({ id: testnet.id });
        }
      }
      const offer = current.accepts[0];
      if (await wallet.getChainId() !== testnet.id) throw new Error("Switch to Bittensor EVM Testnet in your wallet.");
      if (offer.extra.expiresAt - Date.now() / 1000 < 30) {
        setQuote(undefined);
        throw new Error("The quote has expired. Request a fresh quote.");
      }
      const transactionHash = await wallet.sendTransaction({
        account, to: offer.payTo, value: BigInt(offer.amount), data: offer.extra.transactionData,
      });
      const proof = btoa(JSON.stringify({ x402Version: 2, resource: current.resource, accepted: offer,
        payload: { transactionHash } }));
      pendingProof.current = proof;
      setHasProof(true);
      setQuote(undefined);
      try {
        sessionStorage.setItem(pendingKey, proof);
      } catch {
        setMessage("Keep this tab open to retrieve your paid forecast.");
      }
      await redeem(proof);
    } catch (error) {
      setMessage(error instanceof Error ? error.message.split("\n")[0] : "Could not complete the payment.");
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="mt-4">
      {forecast ? <div className="space-y-2 text-sm">
        <p>USDC/USDT0 forecast · {forecast.miner_count} scored miners</p>
        {forecast.thresholds.map(({ threshold_bps, probability_ppm }) =>
          <p key={threshold_bps}>{threshold_bps} bps depeg · {(probability_ppm / 10_000).toFixed(2)}%</p>)}
        <p>Resolves {new Date(forecast.resolves_at * 1000).toUTCString()}</p>
        {transaction && <p className="break-all" style={{ color: color.textMuted }}>Verified Testnet payment <code>{transaction}</code></p>}
      </div> : <>
        {availability !== "ready" && !quote && <p role="status" className="mb-3 text-sm" style={{ color: color.textMuted }}>
          {availability === "awaiting_scored_forecast" ? "Waiting for a forecast backed by settled scores."
            : availability === "payments_unavailable" ? "Test TAO checkout is currently closed."
            : availability === "data_unavailable" ? "The forecast service is temporarily unavailable."
            : "Checking forecast availability…"}
        </p>}
        {quote && <p className="mb-3 break-all text-sm" style={{ color: color.textMuted }}>Receiver {quote.accepts[0].payTo}</p>}
        <button type="button" className="border px-4 py-2 text-sm disabled:opacity-50"
          style={{ borderColor: color.border, color: color.textPrimary }} disabled={busy}
          onClick={() => quote ? void pay(quote) : void check()}>
          {busy ? "Checking…" : quote ? "Pay 0.001 test TAO" : hasProof ? "Retrieve paid forecast"
            : availability === "ready" ? "Get Testnet quote" : "Refresh availability"}
        </button>
      </>}
      {message && <p role="status" className="mt-3 text-sm" style={{ color: color.textMuted }}>{message}</p>}
    </div>
  );
}
