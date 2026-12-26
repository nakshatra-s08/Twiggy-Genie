import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertCircle } from "lucide-react";

interface ErrorBoundaryProps {
  children: ReactNode;
  title?: string;
  description?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("UI error boundary caught an exception:", error.message, info.componentStack);
  }

  private handleReset = () => {
    this.setState({ hasError: false });
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div
        className="flex min-h-screen flex-col items-center justify-center px-4 py-10"
        style={{ backgroundColor: "var(--bg)" }}
        role="alert"
      >
        <div
          className="w-full max-w-md rounded-2xl border p-6 text-center"
          style={{
            backgroundColor: "var(--surface)",
            borderColor: "var(--border)",
            boxShadow: "var(--shadow-md)",
          }}
        >
          <div className="mb-3 flex justify-center">
            <AlertCircle className="h-6 w-6" style={{ color: "var(--danger)" }} aria-hidden="true" />
          </div>
          <h1 className="text-lg font-medium" style={{ color: "var(--ink)" }}>
            {this.props.title ?? "Something went wrong"}
          </h1>
          <p className="mt-2 text-sm" style={{ color: "var(--ink-secondary)" }}>
            {this.props.description ?? "This screen hit an unexpected error. Try reloading to continue."}
          </p>
          <div className="mt-5 flex justify-center gap-2">
            <button
              type="button"
              onClick={this.handleReset}
              className="btn-press rounded-lg border px-4 py-2 text-sm font-medium"
              style={{
                backgroundColor: "var(--bg)",
                borderColor: "var(--border-strong)",
                color: "var(--ink)",
              }}
            >
              Try again
            </button>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="btn-press rounded-lg px-4 py-2 text-sm font-medium"
              style={{
                backgroundColor: "var(--btn-primary-bg)",
                color: "var(--btn-primary-ink)",
              }}
            >
              Reload page
            </button>
          </div>
        </div>
      </div>
    );
  }
}
