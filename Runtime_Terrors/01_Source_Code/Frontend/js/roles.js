// Frontend role matrix and associated department posts (synced from data/department_directory.csv).
// Backend auth remains unchanged (Citizen -> "CITIZEN", all officer posts -> "OFFICER").
const ROLE_MATRIX = {
  citizen: {
    key: "citizen",
    label: "Citizen"
  },
  duty_officer: {
    key: "duty_officer",
    label: "Duty Officer",
    requires_department: true
  },
  supervisor: {
    key: "supervisor",
    label: "Global Supervisor",
    requires_department: false
  },
  senior_officer: {
    key: "senior_officer",
    label: "Senior Officer",
    requires_department: false
  },
  admin: {
    key: "admin",
    label: "Admin",
    requires_department: false
  }
};

function roleRequiresDepartment(roleKey) {
  return Boolean(ROLE_MATRIX[roleKey]?.requires_department);
}

const OFFICER_ROLE_KEYS = ["duty_officer", "supervisor", "senior_officer", "admin"];

const DEPARTMENT_POSTS = [
  { department_id: "ALL", department_name: "District-Wide / All Departments" },
  { department_id: "D001", department_name: "Public Works Department" },
  { department_id: "D002", department_name: "Water Supply Department" },
  { department_id: "D003", department_name: "Sanitation Department" },
  { department_id: "D004", department_name: "Public Health Department" },
  { department_id: "D005", department_name: "Electricity Distribution Department" },
  { department_id: "D006", department_name: "Revenue Department" },
  { department_id: "D007", department_name: "Rural Development Department" },
  { department_id: "D008", department_name: "Municipal Administration" },
  { department_id: "D009", department_name: "Women and Child Development Department" },
  { department_id: "D010", department_name: "Social Justice Department" },
  { department_id: "D011", department_name: "Education Department" },
  { department_id: "D012", department_name: "Transport Department" },
  { department_id: "D013", department_name: "Agriculture Department" },
  { department_id: "D014", department_name: "Animal Husbandry Department" },
  { department_id: "D015", department_name: "Food and Civil Supplies Department" },
  { department_id: "D016", department_name: "Police / Public Safety Liaison" },
  { department_id: "D017", department_name: "District Women Support Cell" },
  { department_id: "D018", department_name: "District Child Protection Unit" },
  { department_id: "D019", department_name: "Disaster Management Cell" },
  { department_id: "D020", department_name: "District Grievance Coordination Cell" },
  { department_id: "OTHER", department_name: "Other Office / Cell" }
];

function buildOfficerRoleOptionsHtml(selected = "") {
  return `<option value="">Select officer post / role</option>` + OFFICER_ROLE_KEYS.map(key => {
    const r = ROLE_MATRIX[key];
    return `<option value="${esc(key)}" ${key === selected ? "selected" : ""}>${esc(r.label)} (${esc(key)})</option>`;
  }).join("");
}

function buildDepartmentPostOptionsHtml(selected = "") {
  return `<option value="">Select associated department / post</option>` + DEPARTMENT_POSTS.map(d =>
    `<option value="${esc(d.department_id)}" ${d.department_id === selected ? "selected" : ""}>${esc(d.department_id)} — ${esc(d.department_name)}</option>`
  ).join("");
}

function getDepartmentPostLabel(id) {
  const match = DEPARTMENT_POSTS.find(d => d.department_id === id);
  return match ? `${match.department_id} — ${match.department_name}` : id;
}
