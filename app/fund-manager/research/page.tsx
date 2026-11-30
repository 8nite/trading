import { ResearchContent } from "@/components/FmResearch";
import { getFmResearch } from "@/lib/fm-research";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default async function ResearchPage({ searchParams }: { searchParams?: { ticker?: string } }) {
  return <ResearchContent data={await getFmResearch()} ticker={searchParams?.ticker} />;
}
