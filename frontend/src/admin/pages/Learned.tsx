import LearnedPanel from "../../components/hud/LearnedPanel";
import { useBrain } from "../../hooks/useBrain";
import { useLearned } from "../../hooks/useLearned";
import { useAdmin } from "../data";
import { PageTitle } from "../ui";

export default function Learned() {
  const { connected } = useAdmin();
  const learned = useLearned(connected, 0);
  const brain = useBrain(connected, 0);
  return (
    <>
      <PageTitle
        title="Gelerntes"
        intro="Was Cat sich gemerkt hat. Du kannst alles einzeln vergessen lassen. Neues bringst du Cat im Chat oder per Sprache bei."
      />
      <LearnedPanel
        rows={learned.rows}
        error={learned.error}
        needed={2}
        onForget={learned.forget}
        onForgetAll={learned.forgetAll}
        brain={brain}
      />
    </>
  );
}
