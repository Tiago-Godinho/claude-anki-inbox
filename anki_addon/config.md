Sets how many new cards **Claude::Inbox** shows each day.

The number grows with the log of the days since you last approved a card:
`normal day × (1 + ln(days away))`, capped at the maximum.

With the defaults (12 and 60): 12 after a day away, 20 after two, 25 after three,
35 after a week, 44 after two weeks, 53 after a month.

- `new_cards_on_a_normal_day`: the number when you approved some cards the day before.
- `most_new_cards_in_a_day`: the cap, however long you've been away.

The limit is worked out once a day, when Anki first shows the deck list. A change here
applies the next time you go back to the deck list. To see more on a particular day, use
Custom Study → "Increase today's new card limit".
