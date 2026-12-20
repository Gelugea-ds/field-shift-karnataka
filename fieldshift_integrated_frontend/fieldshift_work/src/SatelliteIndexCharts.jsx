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
          <CartesianGrid strokeDasharray="3 5" stroke="#203844" />
          <XAxis dataKey="date" tick={{ fontSize: 9, fill: "#829aa7" }} minTickGap={24} axisLine={{ stroke: "#29414d" }} tickLine={false} />
          <YAxis tick={{ fontSize: 9, fill: "#829aa7" }} width={42} axisLine={false} tickLine={false} domain={field === "ndvi" ? [-0.2, 1] : [0, 1]} />
          <Tooltip contentStyle={{ background: "#0d1b27", border: "1px solid #294752", borderRadius: 8, color: "#e7f2f5" }} formatter={value => [value == null ? "Unavailable" : Number(value).toFixed(4), label]} />
          <Line type="monotone" dataKey="value" name={label} stroke={color} strokeWidth={2}
            dot={{ r: 3 }} connectNulls={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
