import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export default function GpmCharts({ observations = [], powerObservations = [], showDaily = true }) {
  // Preserve null-valued dates in the series so the plot has visible gaps instead
  // of joining valid values across missing observations or implying zero rainfall.
  const gpmRows = observations;
  const powerByDate = Object.fromEntries(powerObservations.map(row => [row.date, row.precipitation_mm]));
  const matched = gpmRows.filter(row => powerByDate[row.date] != null)
    .map(row => ({ date: row.date, gpm: row.mean_precipitation_mm_day, power: powerByDate[row.date] }));

  return <>
    {showDaily && gpmRows.length > 0 && <div className="mt-5 w-full">
      <h3 className="mb-2 font-semibold">Daily district mean precipitation</h3>
      <p className="mb-2 text-xs text-gray-500">Gaps indicate unavailable daily observations; missing data is not zero rainfall.</p>
      <div className="h-72">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={gpmRows} margin={{ top: 8, right: 16, left: 0, bottom: 12 }}>
            <CartesianGrid stroke="#203844" strokeDasharray="3 5"/><XAxis dataKey="date" tick={{ fontSize: 9, fill: "#829aa7" }} axisLine={{ stroke: "#29414d" }} tickLine={false}/>
            <YAxis unit=" mm/day" tick={{ fontSize: 9, fill: "#829aa7" }} axisLine={false} tickLine={false}/><Tooltip contentStyle={{ background: "#0d1b27", border: "1px solid #294752", borderRadius: 8, color: "#e7f2f5" }} formatter={value => value == null ? ["Unavailable", "GPM IMERG Final"] : [`${value} mm/day`, "GPM IMERG Final"]}/>
            <Line type="monotone" dataKey="mean_precipitation_mm_day" name="GPM IMERG Final" stroke="#62cce5" strokeWidth={2} dot={false} connectNulls={false}/>
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>}
    {matched.length > 0 && <div className="mt-5 h-72 w-full">
      <h3 className="mb-2 font-semibold">Daily precipitation comparison · {matched.length} matched days</h3>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={matched}>
          <CartesianGrid stroke="#203844" strokeDasharray="3 5"/><XAxis dataKey="date" tick={{ fontSize: 9, fill: "#829aa7" }} axisLine={{ stroke: "#29414d" }} tickLine={false}/>
          <YAxis unit=" mm/day" tick={{ fontSize: 9, fill: "#829aa7" }} axisLine={false} tickLine={false}/><Tooltip contentStyle={{ background: "#0d1b27", border: "1px solid #294752", borderRadius: 8, color: "#e7f2f5" }}/><Legend wrapperStyle={{ color: "#9eb5bf", fontSize: 10 }}/>
          <Line type="monotone" dataKey="gpm" name="GPM IMERG Final" stroke="#62cce5" dot={false}/>
          <Line type="monotone" dataKey="power" name="NASA POWER" stroke="#4de0b4" dot={false}/>
        </LineChart>
      </ResponsiveContainer>
    </div>}
  </>;
}
