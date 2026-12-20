import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<Props, State> {
  public state: State = {
    hasError: false,
    message: '',
  };

  public static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      message: error.message || 'An unexpected rendering error occurred.',
    };
  }

  public componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('SAYRON UI ErrorBoundary caught error:', error, info);
  }

  public render(): ReactNode {
    if (this.state.hasError) {
      return (
        <main className="min-h-screen bg-app text-ink flex items-center justify-center p-6">
          <div className="max-w-md w-full rounded-xl border border-line bg-surface p-6 space-y-3">
            <h1 className="text-base font-semibold tracking-tight text-ink">SAYRON encountered an error</h1>
            <p className="text-sm text-ink-secondary">{this.state.message}</p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="btn-primary px-3.5 py-2 text-sm cursor-pointer"
            >
              Reload window
            </button>
          </div>
        </main>
      );
    }

    return this.props.children;
  }
}
