import { HsiTabs } from "@/components/HsiTabs";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default function HsiOptionsLayout({ children }: { children: React.ReactNode }) {
  return (
    <div>
      <h1 className="text-lg font-medium mb-1">HSI Options</h1>
      <HsiTabs />
      {children}
    </div>
  );
}
