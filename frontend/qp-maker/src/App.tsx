import { Switch, Route, Router as WouterRouter } from "wouter";
import { QueryClient, QueryClientProvider, QueryCache, MutationCache } from "@tanstack/react-query";
import { Toaster } from "@/components/ui/sonner";
import { toast } from "sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ThemeProvider } from "next-themes";
import NotFound from "@/pages/not-found";
import { Layout } from "@/components/layout";

// Pages
import Home from "@/pages/home";
import GeneratePaper from "@/pages/generate";
import QuestionBank from "@/pages/questions";
import History from "@/pages/history";
import Settings from "@/pages/settings";
import Login from "@/pages/login";
import Review from "@/pages/review";

import { setAuthTokenGetter } from "@workspace/api-client-react";

// Initialize auth token getter
setAuthTokenGetter(() => localStorage.getItem("access_token"));

const handleError = (error: any) => {
  if (error?.status === 401 || error?.response?.status === 401) {
    toast.error("Session expired or unauthorized. Please login again.");
    localStorage.removeItem("access_token");
    window.location.href = "/login";
  } else {
    toast.error(`Error: ${error.message || "An unexpected error occurred"}`);
  }
};

const queryClient = new QueryClient({
  queryCache: new QueryCache({
    onError: handleError,
  }),
  mutationCache: new MutationCache({
    onError: handleError,
  }),
});

function Router() {
  return (
    <Switch>
      <Route path="/login" component={Login} />
      <Route path="/" component={Home} />
      <Route path="/generate" component={GeneratePaper} />
      <Route path="/questions" component={QuestionBank} />
      <Route path="/history" component={History} />
      <Route path="/review" component={Review} />
      <Route path="/settings" component={Settings} />
      <Route component={NotFound} />
    </Switch>
  );
}

function App() {
  return (
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem={false}>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <WouterRouter base={import.meta.env.BASE_URL?.replace(/\/$/, "") || ""}>
            <Layout>
              <Router />
            </Layout>
          </WouterRouter>
          <Toaster richColors position="top-right" />
        </TooltipProvider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

export default App;
