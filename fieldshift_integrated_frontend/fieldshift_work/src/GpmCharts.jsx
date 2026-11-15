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
            <CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="date" tick={{ fontSize: 10 }}/>
            <YAxis unit=" mm/day"/><Tooltip formatter={value => value == null ? ["Unavailable", "GPM IMERG Final"] : [`${value} mm/day`, "GPM IMERG Final"]}/>
            <Line type="monotone" dataKey="mean_precipitation_mm_day" name="GPM IMERG Final" stroke="#2563eb" dot={false} connectNulls={false}/>
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>}
    {matched.length > 0 && <div className="mt-5 h-72 w-full">
      <h3 className="mb-2 font-semibold">Daily precipitation comparison · {matched.length} matched days</h3>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={matched}>
          <CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="date" tick={{ fontSize: 10 }}/>
          <YAxis unit=" mm/day"/><Tooltip/><Legend/>
          <Line type="monotone" dataKey="gpm" name="GPM IMERG Final" stroke="#2563eb" dot={false}/>
          <Line type="monotone" dataKey="power" name="NASA POWER" stroke="#ea580c" dot={false}/>
        </LineChart>
      </ResponsiveContainer>
    </div>}
  </>;
}
