import { FundTabs } from "@/components/FundTabs";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default function FundManagerLayout({ children }: { children: React.ReactNode }) {
  return (
    <div>
      <h1 className="text-lg font-medium mb-1">Fund Manager</h1>
      <FundTabs />
      {children}
    </div>
  );
}
