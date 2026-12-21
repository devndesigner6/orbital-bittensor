import { Nav } from "@/components/layout/Nav";
import { Footer } from "@/components/layout/Footer";
import { SubnetDashboard } from "@/components/home/SubnetDashboard";

export const dynamic = "force-dynamic";

export default function Home() {
  return (
    <>
      <Nav />
      <main className="flex-1">
        <SubnetDashboard />
      </main>
      <Footer />
    </>
  );
}
