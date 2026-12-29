// Master grievance categories synced from data/grievance_category_master.csv.
// Used immediately in dropdowns and refreshed from GET /api/categories when available.
const DEFAULT_CATEGORIES = [
  { category_id: "C001", category_name: "Roads and Infrastructure", subcategory_name: "Potholes / damaged roads", department_id: "D001", department_name: "Public Works Department" },
  { category_id: "C002", category_name: "Roads and Infrastructure", subcategory_name: "Footpath / sidewalk damage", department_id: "D001", department_name: "Public Works Department" },
  { category_id: "C003", category_name: "Water Supply", subcategory_name: "Pipeline leakage", department_id: "D002", department_name: "Water Supply Department" },
  { category_id: "C004", category_name: "Water Supply", subcategory_name: "Irregular water supply", department_id: "D002", department_name: "Water Supply Department" },
  { category_id: "C005", category_name: "Water Supply", subcategory_name: "Water quality concern", department_id: "D002", department_name: "Water Supply Department" },
  { category_id: "C006", category_name: "Sanitation and Waste", subcategory_name: "Missed waste collection", department_id: "D003", department_name: "Sanitation Department" },
  { category_id: "C007", category_name: "Sanitation and Waste", subcategory_name: "Open dumping / litter", department_id: "D003", department_name: "Sanitation Department" },
  { category_id: "C008", category_name: "Drainage and Flooding", subcategory_name: "Blocked drainage", department_id: "D003", department_name: "Sanitation Department" },
  { category_id: "C009", category_name: "Street Lighting and Electricity", subcategory_name: "Streetlight not working", department_id: "D005", department_name: "Electricity Distribution Department" },
  { category_id: "C010", category_name: "Street Lighting and Electricity", subcategory_name: "Exposed wire / electrical hazard", department_id: "D005", department_name: "Electricity Distribution Department" },
  { category_id: "C011", category_name: "Public Health Services", subcategory_name: "Public health centre facility issue", department_id: "D004", department_name: "Public Health Department" },
  { category_id: "C012", category_name: "Public Health Services", subcategory_name: "Unsafe public sanitation condition", department_id: "D004", department_name: "Public Health Department" },
  { category_id: "C013", category_name: "Revenue and Land Records", subcategory_name: "Delayed certificate / record service", department_id: "D006", department_name: "Revenue Department" },
  { category_id: "C014", category_name: "Revenue and Land Records", subcategory_name: "Land record correction request", department_id: "D006", department_name: "Revenue Department" },
  { category_id: "C015", category_name: "Rural Civic Services", subcategory_name: "Gram panchayat service issue", department_id: "D007", department_name: "Rural Development Department" },
  { category_id: "C016", category_name: "Municipal Civic Services", subcategory_name: "Public park / public space maintenance", department_id: "D008", department_name: "Municipal Administration" },
  { category_id: "C017", category_name: "Women and Child Welfare", subcategory_name: "Women safety / harassment concern", department_id: "D017", department_name: "District Women Support Cell" },
  { category_id: "C018", category_name: "Women and Child Welfare", subcategory_name: "Child safety / protection concern", department_id: "D018", department_name: "District Child Protection Unit" },
  { category_id: "C019", category_name: "Social Welfare", subcategory_name: "Welfare scheme application delay", department_id: "D010", department_name: "Social Justice Department" },
  { category_id: "C020", category_name: "Education", subcategory_name: "Government school infrastructure issue", department_id: "D011", department_name: "Education Department" },
  { category_id: "C021", category_name: "Transport", subcategory_name: "Bus stop / public transport facility issue", department_id: "D012", department_name: "Transport Department" },
  { category_id: "C022", category_name: "Agriculture", subcategory_name: "Agricultural extension service request", department_id: "D013", department_name: "Agriculture Department" },
  { category_id: "C023", category_name: "Agriculture", subcategory_name: "Irrigation support / canal maintenance", department_id: "D013", department_name: "Agriculture Department" },
  { category_id: "C024", category_name: "Animal Husbandry", subcategory_name: "Veterinary service access issue", department_id: "D014", department_name: "Animal Husbandry Department" },
  { category_id: "C025", category_name: "Food and Civil Supplies", subcategory_name: "Ration shop service grievance", department_id: "D015", department_name: "Food and Civil Supplies Department" },
  { category_id: "C026", category_name: "Public Safety", subcategory_name: "Threat / immediate public safety concern", department_id: "D016", department_name: "Police / Public Safety Liaison" },
  { category_id: "C027", category_name: "Disaster Management", subcategory_name: "Localised flooding / storm damage", department_id: "D019", department_name: "Disaster Management Cell" },
  { category_id: "C028", category_name: "District Coordination", subcategory_name: "Complaint routed to wrong department", department_id: "D020", department_name: "District Grievance Coordination Cell" },
  { category_id: "C029", category_name: "District Coordination", subcategory_name: "Repeated unresolved civic issue", department_id: "D020", department_name: "District Grievance Coordination Cell" },
  { category_id: "C030", category_name: "Public Health Services", subcategory_name: "Confidential medical-service access concern", department_id: "D004", department_name: "Public Health Department" }
];

const OTHER_CATEGORY_VALUE = "OTHER";
const OTHER_FALLBACK_CATEGORY_ID = "C028"; // District Grievance Coordination Cell

let categoryCatalog = [...DEFAULT_CATEGORIES];

function normalizeCategory(c) {
  return {
    category_id: String(c.category_id || "").trim(),
    category_name: String(c.category_name || c.category || "General").trim(),
    subcategory_name: String(c.subcategory_name || c.subcategory || "").trim(),
    department_id: String(c.department_id || c.responsible_department_id || "").trim(),
    department_name: String(c.department_name || c.responsible_department || "").trim()
  };
}

function getCategoryById(id) {
  return categoryCatalog.find(c => c.category_id === id) || null;
}

function buildCategoryOptionsHtml(selectedValue = "", includeAutoOption = true) {
  const groups = new Map();
  for (const c of categoryCatalog) {
    const key = c.category_name || "General";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(c);
  }
  const autoOpt = includeAutoOption
    ? `<option value="" ${selectedValue === "" ? "selected" : ""}>Auto-detect from complaint text (Let AI choose)</option>`
    : "";
  const groupHtml = [...groups.entries()].map(([name, items]) =>
    `<optgroup label="${esc(name)}">${items.map(c =>
      `<option value="${esc(c.category_id)}" ${c.category_id === selectedValue ? "selected" : ""}>${esc(c.category_id)} — ${esc(c.subcategory_name || c.category_name)}</option>`
    ).join("")}</optgroup>`
  ).join("");
  const otherOpt = `<optgroup label="Not Listed"><option value="${OTHER_CATEGORY_VALUE}" ${selectedValue === OTHER_CATEGORY_VALUE ? "selected" : ""}>Other — Not associated with any listed category</option></optgroup>`;
  return autoOpt + groupHtml + otherOpt;
}

async function refreshCategoriesFromApi() {
  if (!session.user?.access_token) return categoryCatalog;
  try {
    const rows = await api.categories();
    if (Array.isArray(rows) && rows.length > 0) {
      const normalized = rows.map(normalizeCategory).filter(c => c.category_id);
      if (normalized.length > 0) categoryCatalog = normalized;
    }
  } catch {
    // Keep DEFAULT_CATEGORIES synced from grievance_category_master.csv
  }
  return categoryCatalog;
}
