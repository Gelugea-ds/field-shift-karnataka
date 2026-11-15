import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export default function SatelliteIndexCharts({ observations, field, label, color }) {
  const rows = (observations || []).map(row => ({
    date: row.date,
    value: row[field] == null ? null : Number(row[field]),
  }));
  if (!rows.some(row => row.value != null)) return null;
  return (
    <div className="mt-4 h-52 w-full" aria-label={`${label} observations chart`}>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={rows} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
          <XAxis dataKey="date" tick={{ fontSize: 10 }} minTickGap={24} />
          <YAxis tick={{ fontSize: 10 }} width={42} domain={field === "ndvi" ? [-0.2, 1] : [0, 1]} />
          <Tooltip formatter={value => [value == null ? "Unavailable" : Number(value).toFixed(4), label]} />
          <Line type="monotone" dataKey="value" name={label} stroke={color} strokeWidth={2}
            dot={{ r: 3 }} connectNulls={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
