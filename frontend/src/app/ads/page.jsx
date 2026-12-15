import Ads from "../../components/Ads";
export default async function Page({ searchParams }) {
  const query = await searchParams;
  const paperId = typeof query.paper === "string" ? query.paper : "";
  return (
    <Ads
      key={paperId}
      paperId={paperId}
      initialTab={query.tab === "companies" && !paperId ? "companies" : "ads"}
    />
  );
}
