import { Component } from "react";

export default class EarthIntroBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error, details) {
    console.error("Field Shift Earth intro render failed; dashboard remains available.", error, details);
  }

  render() {
    if (this.state.failed) {
      return (
        <main className="earth-intro-fallback" role="alert">
          <p className="mission-kicker">FIELD SHIFT · EARTH SYSTEMS</p>
          <h1>Earth view is unavailable</h1>
          <p>The dashboard is ready. You can continue without the 3D intro.</p>
          <div className="mission-error-actions">
            <button className="mission-enter" onClick={this.props.onRetry}><span aria-hidden="true">↻</span> Retry Earth scene</button>
            <button className="mission-skip" onClick={this.props.onContinue}>Continue to dashboard</button>
          </div>
        </main>
      );
    }
    return this.props.children;
  }
}
