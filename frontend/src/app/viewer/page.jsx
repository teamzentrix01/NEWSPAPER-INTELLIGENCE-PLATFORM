import Viewer from "../../components/Viewer";
export default async function Page({ searchParams }) {
  const query = await searchParams;
  return (
    <Viewer key={JSON.stringify([query.paper, query.page])} initialPage={query.page || ""} initialPaper={query.paper || ""} />
  );
}
