
import {

  BrowserRouter,

  Routes,

  Route

} from "react-router-dom";

import HomePage from "./pages/HomePage";
import PlayerPage from "./pages/PlayerPage";
import StudioPage from "./pages/StudioPage";

export default function App() {

  return (

    <BrowserRouter>

      <Routes>

        <Route

          path="/"

          element={<HomePage />}

        />

        <Route

          path="/player"

          element={<PlayerPage />}

        />

        <Route path="/studio" element={<StudioPage />} />
      </Routes>

    </BrowserRouter>

  );

}
