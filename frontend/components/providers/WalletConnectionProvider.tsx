"use client";

import { createContext, useContext, useRef, useState, type ReactNode } from "react";
import { useConnect, useConnectors } from "wagmi";
import { color } from "@/constants";

const WalletConnection = createContext<(() => void) | null>(null);

export function useWalletConnection() {
  const open = useContext(WalletConnection);
  if (!open) throw new Error("Wallet connection provider is unavailable");
  return open;
}

export function WalletConnectionProvider({ children }: { children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const connectors = useConnectors();
  const { connect, isPending } = useConnect();
  const [message, setMessage] = useState("");

  return (
    <WalletConnection.Provider value={() => {
      setMessage("");
      if (!dialog.current?.open) dialog.current?.showModal();
    }}>
      {children}
      <dialog ref={dialog} aria-labelledby="wallet-dialog-title"
        className="m-auto w-[calc(100%-2rem)] max-w-sm border p-5 backdrop:bg-black/65"
        style={{ background: color.bg, borderColor: color.border, color: color.textPrimary }}>
        <div className="flex items-center justify-between gap-4">
          <h2 id="wallet-dialog-title" className="text-xl">Connect wallet</h2>
          <button type="button" onClick={() => dialog.current?.close()} className="px-2 py-1 text-sm underline">Close</button>
        </div>
        <p className="mt-2 text-sm" style={{ color: color.textMuted }}>Choose an EVM wallet for swaps and liquidity.</p>
        <div className="mt-4 grid gap-2">
          {connectors.map((connector) => (
            <button key={connector.uid} type="button" disabled={isPending}
              className="border px-4 py-3 text-left text-sm disabled:opacity-60"
              style={{ borderColor: color.border }}
              onClick={() => {
                setMessage("");
                connect({ connector }, {
                  onSuccess: () => dialog.current?.close(),
                  onError: (error) => setMessage(error.message.split("\n")[0]),
                });
              }}>
              {connector.id === "injected" ? "Browser wallet" : connector.name}
            </button>
          ))}
          {!connectors.length && <p className="text-sm">Open Orbital in a browser with a wallet installed.</p>}
        </div>
        {(message || isPending) && <p className="mt-3 break-words text-sm" role="status">
          {message || "Approve the connection in your wallet."}
        </p>}
      </dialog>
    </WalletConnection.Provider>
  );
}
