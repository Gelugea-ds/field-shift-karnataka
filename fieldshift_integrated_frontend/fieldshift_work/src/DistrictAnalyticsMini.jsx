import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

const tooltipStyle = {
  background: "#081722",
  border: "1px solid rgba(90, 224, 186, 0.28)",
  borderRadius: 8,
  color: "#e7f6f2",
  fontSize: 11,
  padding: "6px 9px",
};

export function CompactObservationChart({
  title,
  subtitle,
  observations = [],
  field,
  unit,
  color = "#4de0b4",
  gradientId = "obs-grad",
  domain,
  height = 104,
  emptyText = "No observations loaded for this district and window.",
  loading = false,
}) {
  const rows = (observations || []).map(row => ({
    date: row.date,
    value: row[field] == null ? null : Number(row[field]),
  }));
  const hasValues = rows.some(row => Number.isFinite(row.value));
  const validCount = rows.filter(row => Number.isFinite(row.value)).length;

  return (
    <div className="mini-chart-card">
      <div className="mini-chart-head">
        <div>
          <strong>{title}</strong>
          <span>{subtitle}</span>
        </div>
        <b className={hasValues ? "is-live" : ""}>
          {loading ? "CHECKING" : hasValues ? `${validCount} OBS` : "NO DATA"}
        </b>
      </div>

      {hasValues ? (
        <div style={{ width: "100%", height }}>
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={rows} margin={{ top: 6, right: 6, left: -20, bottom: 0 }}>
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={color} stopOpacity={0.34} />
                  <stop offset="95%" stopColor={color} stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="rgba(128,174,191,0.12)" strokeDasharray="3 4" vertical={false} />
              <XAxis
                dataKey="date"
                tick={{ fontSize: 8, fill: "#7d97a4" }}
                minTickGap={22}
                axisLine={{ stroke: "rgba(128,174,191,0.16)" }}
                tickLine={false}
              />
              <YAxis
                tick={{ fontSize: 8, fill: "#7d97a4" }}
                axisLine={false}
                tickLine={false}
                domain={domain || ["auto", "auto"]}
              />
              <Tooltip
                contentStyle={tooltipStyle}
                formatter={value => [
                  value == null ? "Unavailable" : `${Number(value).toFixed(field === "ndvi" || field === "soil_moisture_m3_m3" ? 3 : 2)}${unit ? ` ${unit}` : ""}`,
                  title,
                ]}
              />
              <Area
                type="monotone"
                dataKey="value"
                stroke={color}
                strokeWidth={1.8}
                fill={`url(#${gradientId})`}
                connectNulls={false}
                isAnimationActive={false}
                dot={validCount <= 16 ? { r: 2, fill: color } : false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <p className="mini-chart-empty">{loading ? "Checking backend for processed observations…" : emptyText}</p>
      )}
    </div>
  );
}
