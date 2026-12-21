import { color } from "@/constants";

export function Footer() {
  return (
    <footer className="mx-auto grid w-full max-w-7xl gap-8 border-t px-6 py-10 md:grid-cols-[1fr_1fr_1fr]" style={{ borderColor: color.border, color: color.textMuted }}>
      <div>
        <p className="text-lg" style={{ color: color.textPrimary }}>Orbital</p>
        <p className="mt-2 text-sm">Bittensor Testnet · NetUID 744</p>
      </div>
      <div>
        <h2 className="text-sm font-medium" style={{ color: color.textPrimary }}>Team</h2>
        <ul className="mt-2 space-y-1 text-sm">
          <li>Hemanth Peddada · Project lead</li>
          <li>C Sai Prathyun Gupta</li>
        </ul>
      </div>
      <nav aria-label="Project resources" className="space-y-1 text-sm">
        <a className="block underline" href="https://github.com/devndesigner6/orbital-bittensor">GitHub</a>
        <a className="block underline" href="https://orbital-bittensor-api.onrender.com/v1/ladder">Ladder API</a>
        <a className="block underline" href="https://www.paradigm.xyz/2025/06/orbital">Orbital research</a>
      </nav>
    </footer>
  );
}
