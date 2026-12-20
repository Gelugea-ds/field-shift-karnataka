import { CloudSun, Crosshair, LayoutDashboard, Map, MapPin, Play, SkipForward, Sprout, Tractor } from "lucide-react";
import { districts } from "./data";

const navigation = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "District Explorer", icon: Map },
  { name: "Climate Intelligence", icon: CloudSun },
  { name: "Farmer Profile", icon: Tractor },
  { name: "Rotation Planner", icon: Sprout },
];

export default function FieldHeader({
  headerRef,
  activePage,
  onNavigate,
  selectedName,
  onSelectDistrict,
  dataStatus = "CONNECTING",
  imageryStatus = "loading",
  dataOnline = false,
  intro = false,
  onSkip,
  onReplay,
}) {
  return (
    <header ref={headerRef} className={`field-header ${intro ? "field-header-immersive" : ""}`}>
      <button
        type="button"
        className="field-brand"
        onClick={() => (intro ? onSkip?.() : onNavigate("Overview"))}
        aria-label="Field Shift overview"
      >
        <span className="field-brand-mark"><Crosshair size={19} /></span>
        <span className="field-brand-copy">
          <strong>FIELD SHIFT</strong>
          <small>EARTH TO FARM · KARNATAKA</small>
        </span>
      </button>

      <nav className="field-nav" aria-label="Mission sections">
        {navigation.map(item => {
          const Icon = item.icon;
          const active = !intro && activePage === item.name;
          return (
            <button
              type="button"
              key={item.name}
              onClick={() => onNavigate(item.name)}
              className={`field-nav-item ${active ? "is-active" : ""}`}
              aria-current={active ? "page" : undefined}
            >
              <Icon size={15} />
              <span>{item.name}</span>
            </button>
          );
        })}
      </nav>

      <div className="field-header-actions">
        <label className="district-select-wrap" title="Jump to a Karnataka district">
          <MapPin size={14} />
          <select
            aria-label="Select district"
            value={selectedName}
            onChange={event => onSelectDistrict(event.target.value)}
          >
            {districts.map(d => (
              <option key={d.name} value={d.name}>{d.name}</option>
            ))}
          </select>
        </label>

        <span className="mission-connection" title="Backend boundary & API status">
          <span className={dataOnline ? "status-live" : "status-idle"} />
          {dataStatus}
        </span>

        <span
          className={`mission-imagery-status imagery-${imageryStatus}`}
          title="Cesium satellite imagery status"
        >
          IMG {imageryStatus.toUpperCase()}
        </span>

        {intro ? (
          <button type="button" className="intro-replay" onClick={onSkip}>
            <SkipForward size={14} />
            <span>Skip intro</span>
          </button>
        ) : (
          <button type="button" className="intro-replay" onClick={onReplay}>
            <Play size={14} />
            <span>Replay intro</span>
          </button>
        )}
      </div>
    </header>
  );
}
