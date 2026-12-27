"use client";

import { WagmiProvider } from "wagmi";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { createWagmiConfig } from "@/lib/wagmi";
import { WalletConnectionProvider } from "./WalletConnectionProvider";

export function Web3Provider({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(() => new QueryClient());
  const [config] = useState(() => createWagmiConfig());
  return (
    <WagmiProvider config={config}>
      <QueryClientProvider client={queryClient}>
        <WalletConnectionProvider>{children}</WalletConnectionProvider>
      </QueryClientProvider>
    </WagmiProvider>
  );
}
