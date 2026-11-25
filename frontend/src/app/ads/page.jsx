import Ads from "../../components/Ads";
export default async function Page({ searchParams }) {
  return (
    <Ads
      initialTab={
        (await searchParams).tab === "companies" ? "companies" : "ads"
      }
    />
  );
}
