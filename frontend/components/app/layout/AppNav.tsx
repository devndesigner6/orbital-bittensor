"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useAccount, useDisconnect, useChainId, useSwitchChain } from "wagmi";
import { CHAIN_IDS, PRIMARY_CHAIN_ID } from "@/lib/crosschain";
import { color, typography } from "@/constants";
import { useWalletConnection } from "@/components/providers/WalletConnectionProvider";
import { List as Menu, X } from "@phosphor-icons/react";

const LINKS = [
  { href: "/app/subnet",       label: "Subnet"       },
  { href: "/app/forecast",     label: "Forecasts"    },
  { href: "/app/swap",         label: "Swap"         },
  { href: "/app/pools",        label: "Pools"        },
  { href: "/app/positions",    label: "Positions"    },
  { href: "/app/transactions", label: "Transactions" },
] as const;

function short(addr: string) {
  return addr.slice(0, 6) + "…" + addr.slice(-4);
}

// Deterministic wallet avatar: a 2-stop gradient seeded by the address.
function avatarGradient(addr: string) {
  const a = addr.toLowerCase().replace("0x", "").padEnd(12, "0");
  const h1 = parseInt(a.slice(0, 6), 16) % 360;
  const h2 = parseInt(a.slice(6, 12), 16) % 360;
  return `linear-gradient(135deg, hsl(${h1} 70% 56%), hsl(${h2} 72% 46%))`;
}

export function AppNav() {
  const pathname = usePathname();
  const { address, isConnected } = useAccount();
  const openWallet               = useWalletConnection();
  const { disconnect }           = useDisconnect();
  const chainId                  = useChainId();
  const { switchChain }          = useSwitchChain();
  const [isMounted, setIsMounted] = useState(false);
  const [menuOpen, setMenuOpen]   = useState(false);

  useEffect(() => { setIsMounted(true); }, []);
  useEffect(() => { setMenuOpen(false); }, [pathname]);

  const readOnlyPage = pathname === "/app/subnet" || pathname === "/app/forecast";
  const showConnectedWallet = isMounted && isConnected && address;
  const wrongChain = !readOnlyPage && isMounted && isConnected && !(CHAIN_IDS as readonly number[]).includes(chainId);

  return (
    <>
      <nav
        className="sticky top-0 z-40 flex items-center h-14 px-4 md:px-12 gap-8"
        style={{
          backgroundColor: color.bg,
        }}
      >
        <Link href="/" aria-label="Orbital home" className="flex items-center shrink-0">
          <span
            role="img"
            aria-label="Orbital"
            style={{
              display: "inline-block",
              width: 26,
              height: 26,
              backgroundColor: color.textPrimary,
              WebkitMaskImage: "url(/logo.svg)",
              maskImage: "url(/logo.svg)",
              WebkitMaskSize: "contain",
              maskSize: "contain",
              WebkitMaskRepeat: "no-repeat",
              maskRepeat: "no-repeat",
              WebkitMaskPosition: "center",
              maskPosition: "center",
            }}
          />
        </Link>

        <div className="hidden lg:flex items-center gap-6 shrink-0">
          {LINKS.map(({ href, label }) => {
            const active =
              pathname === href ||
              (href === "/app/pools" && pathname.startsWith("/app/pool/")) || pathname.startsWith(href + "/");
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                style={{
                  fontFamily: typography.p2.family,
                  fontSize: typography.p2.size,
                  letterSpacing: "-0.01em",
                  color: active ? color.textPrimary : color.textMuted,
                }}
              >
                {label}
              </Link>
            );
          })}
        </div>

        {/* push everything below to the right end */}
        <div className="flex-1" />

        <div className="flex items-center gap-2 shrink-0">
          {wrongChain && (
            <button
              onClick={() => switchChain({ chainId: PRIMARY_CHAIN_ID })}
              className="hidden lg:flex items-center h-9 px-3 hover:opacity-90 transition-opacity"
              style={{
                color: color.error,
                backgroundColor: `${color.error}1f`,
                fontFamily: typography.caption.family,
                fontSize: "11px",
                fontWeight: 500,
                letterSpacing: "0.02em",
                cursor: "pointer",
              }}
            >
              Wrong network, switch
            </button>
          )}
          {!readOnlyPage && (showConnectedWallet ? (
            <button
              onClick={() => disconnect()}
              aria-label="Disconnect wallet"
              className="flex items-center gap-2 h-9 px-3 hover:bg-(--color-surface-3) transition-colors"
              style={{
                color: color.textPrimary,
                backgroundColor: color.surface2,
                fontFamily: "var(--font-mono)",
                fontSize: "11px",
                letterSpacing: "0.02em",
                cursor: "pointer",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              <span
                aria-hidden
                style={{ width: 16, height: 16, borderRadius: "50%", background: avatarGradient(address), flexShrink: 0 }}
              />
              {short(address)}
            </button>
          ) : (
            <button
              onClick={openWallet}
              className="flex items-center h-9 px-4"
              style={{
                backgroundColor: color.textPrimary,
                color: color.bg,
                fontFamily: typography.p2.family,
                fontSize: typography.p2.size,
                letterSpacing: "-0.01em",
                cursor: "pointer",
                whiteSpace: "nowrap",
              }}
            >
              Connect wallet
            </button>
          ))}

          <button
            className="lg:hidden flex items-center justify-center w-9 h-9"
            onClick={() => setMenuOpen(v => !v)}
            aria-label="Toggle menu"
            aria-expanded={menuOpen}
          >
            {menuOpen
              ? <X size={16} color={color.textPrimary} weight="regular" />
              : <Menu size={16} color={color.textPrimary} weight="regular" />}
          </button>
        </div>
      </nav>

      {menuOpen && (
        <div
          className="lg:hidden fixed top-14 left-0 right-0 z-50 px-4 md:px-12 py-4"
          style={{ backgroundColor: color.bg }}
        >
          {wrongChain && (
            <button
              onClick={() => { switchChain({ chainId: PRIMARY_CHAIN_ID }); setMenuOpen(false); }}
              className="w-full text-left py-3"
              style={{
                color: color.error,
                fontFamily: typography.p2.family,
                fontSize: typography.p2.size,
                cursor: "pointer",
              }}
            >
              ⚠ Wrong network, tap to switch
            </button>
          )}
          {LINKS.map(({ href, label }) => {
            const active =
              pathname === href ||
              (href === "/app/pools" && pathname.startsWith("/app/pool/")) || pathname.startsWith(href + "/");
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className="flex items-center py-3"
                style={{
                  fontFamily: typography.p2.family,
                  fontSize: "16px",
                  letterSpacing: "-0.01em",
                  color: active ? color.textPrimary : color.textMuted,
                }}
              >
                {label}
              </Link>
            );
          })}
        </div>
      )}
    </>
  );
}
