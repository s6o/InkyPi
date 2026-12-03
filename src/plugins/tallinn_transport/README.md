# Tallinn's Public Transport (TTP)

Tallinn's public transport has a webpage: https://transport.tallinn.ee

## Plugin functionality

As we cannot and don't want to render the webpage directly the plugin needs to
scrape the TTP website for the required information. When scraping the required
information the user-agent must correspond to a valid browser: Firefox, Safari or
Chrome.

Several transport options exist:

* [bus](https://transport.tallinn.ee/#bus)
* [trolly](https://transport.tallinn.ee/#trol)
* [tram](https://transport.tallinn.ee/#tram)

Don't include the Harju country transportation options, only the list above.
Night buses (routes 91–96) are excluded too (decided 2026-12-03, see PLAN.md D12).

Each transportation type has numbered routes, route names and set of stop names
depending on the chosen route and route direction.

The plugin's local copy of this data is to be captured separately in a local
SQLite database. The local data capture is part of the plugin's refresh cycle/interval.
The local data refresh will take several scrape request, thus plan accordingly, ie request
frequeny should not be below 500ms and not above 2 seconds. Each request should
capture as much of the required data as possible, to minimize the number of requests.

Each stop has a timetable or timetables. In case of timetables, the weekdays (tööpäev)
are a separate column. Weekends and national holidays can have a separate timetable.

Each timetable row start by listing the full hour and subsequent numbers indicate
minutes in that hour, combining the first number of the row and a subsequent
number will give the departure time.

For each departure stop departure time a corresponding arrival time exists for
the next stop on a chosen route. These arrival times must also be captured locally
to support the required e-ink screen display functionality.

### Settings page

Working from the plugin's locally cached transportation data the settings form
must allow configuration of 1-3 different routes, route directions and specific
stops on that route, i.e. the screen will show 1-3 selected stop timetables.

Top Level configurations:

* Font Size: drop-down with same size options as in the Calendar plugin

A Route configuration controls:

* Transport type: drop-down with Bus, Trolly, Tram
* Route: drop-down of chosen transport type routes and for each route:  <Route Number> <Route Name>
* Route Direction: drop-down of chosen route direction options
* Departure Stop: drop-down of stop names accordingly to selected route direction
* Destination Stop: drop-down of stop names accordingly to selected route direction

There can be 1-3 route configuration sub-forms.

As is evident from the route configuration controls is filtering down hierarchical
data, when planning local transport data storage options, take this into account.

### E-Ink Screen layout

Don't recreate the TTP website timetable layout for our screen. The TTP website
is interactive, our E-ink screen is not.

For each configured stop the screen timetable is a 3-column table with a header
row spanning all columns. The header's 1s row must show the transportation type icon,
the route number in a rounded corner black square with white text and the route name,
wrapping the route on 2 lines in height of the route number square. The header's
2nd row must show the configured `Departure Stop` `-->` `Destination Stop`.

First column of the timetable must show the departure time from the configured
`Departure Stop`, second or middle column must show an arrow `-->` and the 3rd column
must show the respective arrival time for the configured `Desination Stop`. That
is every timetable time row will show a pair of departure and arrival times.

Its unlikely that all departure-arrival time pairs e.g. HH:MM --> HH:MM will fit
vertically on the screen, thus for every visible stop timetable column the shown
timetable rows must shift in accordance with current time (wall clock) of day,
given the plugin's refresh interval.

Depending on how many stops from 3 possible are configured adjust timetable
layout accordingly:

#### 1 stop

Show all departure-arraival time pairs for the same route in 3 separate vertical
timetables, similar to 3 configured stops, but in this case all times are for
the single stop.

#### 2 Stops

Show 2 separate route timetables with equal amount of spacing.

#### 3 stops

Show 3 separate route timetables with equal amount of spacing.
