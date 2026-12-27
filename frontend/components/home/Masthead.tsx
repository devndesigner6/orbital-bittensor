import { color, typography } from "@/constants";
import { Emphasized } from "./Emphasized";
import { SectionLabel } from "./SectionLabel";

const INDEX = [
  ["01", "Problem", "problem"],
  ["02", "Solution", "solution"],
  ["03", "Principles", "principles"],
  ["04", "Mechanics", "mechanics"],
  ["05", "Architecture", "architecture"],
  ["06", "Versus", "versus"],
  ["07", "Deployed", "deployed"],
  ["08", "References", "references"],
] as const;

export function Masthead() {
  return (
    <>
      {/* I. Giant title */}
      <section
        className="mx-6 overflow-hidden"
      >
        <SectionLabel  chapter="I" section="00" path="Orbital" />
        <div className="relative pt-16 pb-10 md:pt-24 md:pb-16">
          <div className="grid grid-cols-12 gap-5">
            <h1
              aria-label="I. Orbital"
              className="flex w-full min-w-0 items-center justify-between gap-3 md:gap-6 col-span-12"
              style={{
                fontFamily: typography.h1.family,
                fontWeight: 400,
                letterSpacing: "-0.05em",
                lineHeight: "0.85",
              }}
            >
              <span
                role="img"
                aria-label="Orbital"
                style={{
                  display: "inline-block",
                  flexShrink: 0,
                  width: "clamp(40px, 9vw, 120px)",
                  height: "clamp(40px, 9vw, 120px)",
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
              <span
                className="text-right whitespace-nowrap"
                style={{
                  fontSize: "clamp(44px, 12.5vw, 200px)",
                  color: color.textPrimary,
                  fontWeight: 500,
                  letterSpacing: "-0.055em",
                }}
              >
                ORBITAL
              </span>
            </h1>
          </div>
        </div>
      </section>

      {/* I. Intro with emphasized copy */}
      <section
        className=" mx-6"
        style={{ borderColor: color.border }}
      >
        <SectionLabel border chapter="I" section="00" path="ORBITAL / INTRODUCTION" />
        <div className="grid grid-cols-12 gap-5 pt-14 pb-16">
          <div className="col-span-12">
          <Emphasized
            size="clamp(30px, 4.2vw, 56px)"
            lineHeight="1.1"
            segments={[
              { t: "Orbital", v: "on" },
              { t: " is a ", v: "off" },
              { t: "Bittensor subnet", v: "on" },
              { t: " for stablecoin liquidity", v: "off" },
              { t: ".", v: "green" },
              " ",
              { t: "Miners compete to allocate capital across 31 depeg bands and forecast stablecoin risk", v: "on" },
              { t: ". The app lets you swap stablecoins and manage positions in Orbital pools", v: "off" },
              { t: ".", v: "green" },
            ]}
          />
          </div>

          {/* CTA row */}
          <div className="col-span-12 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-[auto_auto] gap-5 mt-12 w-fit">
            <a
              href="/app"
              className="inline-grid grid-flow-col auto-cols-max items-center gap-3 px-6 py-3 transition-colors hover:opacity-90"
              style={{
                backgroundColor: color.textPrimary,
                color: color.bg,
                fontFamily: typography.p1.family,
                fontSize: typography.p1.size,
                fontWeight: 500,
                letterSpacing: typography.p1.letterSpacing,
              }}
            >
              Launch App
              <span aria-hidden>→</span>
            </a>
            <a
              href="/app/subnet"
              className="inline-grid grid-flow-col auto-cols-max items-center gap-3 px-6 py-3 border transition-colors hover:bg-white/4"
              style={{
                borderColor: color.border,
                color: color.textPrimary,
                fontFamily: typography.p1.family,
                fontSize: typography.p1.size,
                letterSpacing: typography.p1.letterSpacing,
              }}
            >
              Explore the subnet
              <span aria-hidden>→</span>
            </a>

          </div>

          {/* /INDEX */}
          <div
            className="col-span-12 grid grid-cols-12 gap-5 mt-24 pt-2 border-t "
            style={{ borderColor: color.borderSubtle }}
          >
            <div
              className="col-span-12 md:col-span-2 mb-2 md:mb-0 md:pt-2"
              style={{
                fontFamily: "var(--font-mono)",
                fontSize: "10px",
                letterSpacing: "0.1em",
                color: color.textMuted,
                textTransform: "uppercase",
              }}
            >
              / INDEX
            </div>
            <ul className="col-span-12 md:col-span-10 grid grid-cols-2 md:grid-cols-3 gap-5 md:gap-x-10">
              {INDEX.map(([n, label, target]) => (
                <li
                  key={n}
                  className="grid grid-cols-[24px_1fr] items-baseline gap-5 py-2 border-b border-dashed"
                  style={{ borderColor: color.borderSubtle }}
                >
                  <span
                    style={{
                      fontFamily: "var(--font-mono)",
                      fontSize: "13px",
                      color: color.textMuted,
                      letterSpacing: "0.04em",
                      minWidth: 24,
                    }}
                  >
                    {n}
                  </span>
                  <a href={`#${target}`} className="hover:underline focus-visible:underline"
                    style={{
                      fontFamily: typography.p1.family,
                      fontSize: "17px",
                      color: color.textPrimary,
                      letterSpacing: "-0.02em",
                    }}
                  >
                    {label}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>
    </>
  );
}
