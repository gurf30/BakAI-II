import React, { createContext, useContext, useState } from "react";
import moment from "moment";

// The date picked in the date strip — shared by the injections screen and the
// "done" tab statistics so both always refer to the same day.
const SelectedDateContext = createContext({ selectedDate: null, setSelectedDate: () => {} });

export function SelectedDateProvider({ children }) {
  const [selectedDate, setSelectedDate] = useState(() => moment().format("YYYY-MM-DD"));
  return (
    <SelectedDateContext.Provider value={{ selectedDate, setSelectedDate }}>
      {children}
    </SelectedDateContext.Provider>
  );
}

export function useSelectedDate() {
  return useContext(SelectedDateContext);
}