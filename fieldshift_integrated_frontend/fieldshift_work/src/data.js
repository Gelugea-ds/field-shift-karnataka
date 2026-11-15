// Selector names mirror backend/data/districts.json. Geometries and climate
// measurements are loaded from the API; this file intentionally contains no samples.
export const districts = [
  "Bagalkote", "Ballari", "Belagavi", "Bengaluru Rural", "Bengaluru Urban",
  "Bidar", "Chamarajanagar", "Chikkaballapura", "Chikkamagaluru",
  "Chitradurga", "Dakshina Kannada", "Davanagere", "Dharwad", "Gadag",
  "Hassan", "Haveri", "Kalaburagi", "Kodagu", "Kolar", "Koppal", "Mandya",
  "Mysuru", "Raichur", "Ramanagara", "Shivamogga", "Tumakuru", "Udupi",
  "Uttara Kannada", "Vijayanagara", "Vijayapura", "Yadgir",
].map(name => ({ name }));
