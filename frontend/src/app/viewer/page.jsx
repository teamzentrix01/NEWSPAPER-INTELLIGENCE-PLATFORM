import Viewer from "../../components/Viewer";
export default async function Page({ searchParams }) {
  const query = await searchParams;
  return (
    <Viewer initialPage={query.page || ""} initialPaper={query.paper || ""} />
  );
}
