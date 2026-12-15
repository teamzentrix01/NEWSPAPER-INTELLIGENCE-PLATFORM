const phone = /(?<!\d)(?:\+?91[- ]?)?[6-9]\d{4}[- ]?\d{5}(?!\d)/g;

function readable(raw) {
  let text = raw.normalize("NFC").replace(/\s+/g, " ").trim();
  // Keep a recognizable name after a misread logo, without guessing its text.
  const name = text.search(/\b(?:Dr|Prof|Mr|Mrs|Ms)\.?\s*[A-Z]/);
  if (name > 0 && (/[=<>¢�]/.test(text.slice(0, name)) || /^[^\p{L}]*[a-z]{1,3} $/u.test(text.slice(0,name)))) text = text.slice(name);
  if (/[<>�]|[a-z]{3,}[\u0900-\u097f]|[\u0900-\u097f][a-z]{3,}/.test(text)) return "";
  text = text.replace(/^[^\p{L}\d₹+@]+/u, "").replace(/[\s|~`]+$/, "");
  const letters = text.match(/\p{L}/gu) || [];
  if (letters.length < 2 && !/\d{2,}|\d[%₹]/.test(text)) return "";
  if (/^[a-z]{1,3}\s+[a-z]{1,3}$/.test(text) || /^[a-z]{1,3}$/.test(text)) return "";
  if (/^[\u0900-\u097f][a-z]+$/i.test(text)) return "";
  if (/^पता[.:।\s]/.test(text)) text = text.replace(/^पता[.:।\s]+/, "");
  if (!/@|www\.|https?:/i.test(text)) {
    text = text.replace(/([A-Z]{3,})\.(?=[A-Z]{3,})/g, "$1 ")
      .replace(/\bDr\.(?=[A-Z])/g, "Dr. ")
      .replace(/([\u0900-\u097f])(?=\d)/g, "$1 ");
  }
  return text;
}

export function adDetails(result) {
  const lines = result.ocr_lines?.length ? result.ocr_lines :
    result.elements?.length ? result.elements : (result.text || "").split("\n").map(text => ({ text }));
  const groups = new Map();
  const seen = new Set();
  function add(label, value) {
    const key = value.toLowerCase().replace(/\s/g, "");
    if (!key || seen.has(key)) return;
    seen.add(key);
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(value);
  }
  for (const line of lines) {
    const raw = line.text || "";
    if (line.confidence != null && line.confidence < 0.45) continue;
    const rest = raw.replace(phone, number => {
      add("Phone", number);
      return " ";
    });
    if (rest !== raw && !/[\p{L}]{4}/u.test(rest.replace(/phone|call|contact|mobile|whatsapp/gi, ""))) continue;
    const text = readable(rest);
    if (!text) continue;
    const label = /\b(MBBS|DMRD|MD|MS|BDS|DNB|MDS|PhD)\b/i.test(text) ? "Qualifications" :
      /\b(consultant|radiologist|surgeon|specialist|physician|professor|director|manager|engineer|advocate)\b/i.test(text) ? "Designation" :
      /@|www\.|https?:/i.test(text) ? "Contact" :
      /^(पता|address\b)|रोड|मार्ग|\b(road|street|nagar|near)\b/i.test(raw) ? "Address" :
      /\d\s*(?:am|pm)\b|24\/7|बजे/i.test(text) ? "Hours" :
      /^(?:Dr\.|डॉ)/i.test(text) ? "Doctor" :
      /\b(centre|center|hospital|clinic|school|college|ltd|limited)\b|सेंटर|अस्पताल/i.test(text) ? "Name" :
      "Details";
    if (label === "Details" && (/^([\u0904-\u0939])\1+$/.test(text) || /[“”]{2}|^[a-z]{1,3} [\u0900-\u097f]| [a-z]{3} [\u0900-\u097f]/.test(text))) continue;
    add(label, text);
  }
  if (groups.has("Designation") && groups.has("Details")) {
    groups.set("Details", groups.get("Details").filter(t => !/^Senior /i.test(t) ||
      !groups.get("Designation").some(d => /^Senior /i.test(d))));
  }
  if (groups.get("Name")?.some(t => /[\u0900-\u097f]/.test(t)))
    groups.set("Name", groups.get("Name").filter(t => !/[a-z][A-Z]{5,}/.test(t)));
  if (groups.get("Address")?.length > 1)
    groups.set("Address", groups.get("Address").filter(t => !/^प्रता[.]/.test(t)));
  return ["Name", "Doctor", "Qualifications", "Designation", "Details", "Hours", "Phone", "Contact", "Address"]
    .filter(label => groups.get(label)?.length).map(label => [label, groups.get(label)]);
}
