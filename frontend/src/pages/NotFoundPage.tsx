import { Compass } from "lucide-react";
import { Link } from "react-router";
import { Page } from "../components/page";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";

export function NotFoundPage() {
  return (
    <Page>
      <EmptyState
        icon={Compass}
        title="Page not found"
        description="This address does not match any page."
        action={
          <Button asChild>
            <Link to="/workflows">Go to workflows</Link>
          </Button>
        }
      />
    </Page>
  );
}
